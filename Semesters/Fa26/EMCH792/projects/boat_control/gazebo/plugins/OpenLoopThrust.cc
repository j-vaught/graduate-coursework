// Direct thrust, hull damping, and truth logging. Author J.C. Vaught.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <mutex>
#include <optional>
#include <stdexcept>

#include <gz/msgs/boolean.pb.h>
#include <gz/msgs/camera_info.pb.h>
#include <gz/msgs/double.pb.h>
#include <gz/msgs/vector3d.pb.h>
#include <gz/plugin/Register.hh>
#include <gz/sim/Link.hh>
#include <gz/sim/Model.hh>
#include <gz/sim/System.hh>
#include <gz/sim/Util.hh>
#include <gz/sim/components/AngularVelocityCmd.hh>
#include <gz/sim/components/LinearVelocityCmd.hh>
#include <gz/transport/Node.hh>

namespace blueboat
{
class OpenLoopThrust : public gz::sim::System,
    public gz::sim::ISystemConfigure, public gz::sim::ISystemPreUpdate,
    public gz::sim::ISystemPostUpdate
{
  public: void Configure(const gz::sim::Entity &_entity,
      const std::shared_ptr<const sdf::Element> &_sdf,
      gz::sim::EntityComponentManager &_ecm, gz::sim::EventManager &) override
  {
    const gz::sim::Model model(_entity);
    const auto entity = model.LinkByName(_ecm, "base_link");
    if (entity == gz::sim::kNullEntity)
      throw std::runtime_error("Open-loop experiment requires base_link");
    this->link = gz::sim::Link(entity);
    this->link.EnableVelocityChecks(_ecm);
    this->directForce = _sdf->Get<bool>("direct_force", false).first;
    this->stepStartSchedule = _sdf->Get<bool>("step_start_schedule", false).first;
    if (this->directForce)
    {
      this->portLink = gz::sim::Link(model.LinkByName(_ecm, "port_propeller_link"));
      this->starboardLink = gz::sim::Link(model.LinkByName(_ecm, "starboard_propeller_link"));
      if (!this->portLink.Valid(_ecm) || !this->starboardLink.Valid(_ecm))
        throw std::runtime_error("Direct thrust requires both propeller links");
    }
    else
    {
      const std::string prefix = "/model/" + model.Name(_ecm) + "/joint/";
      this->port = this->node.Advertise<gz::msgs::Double>(
          prefix + "port_propeller_joint/cmd_thrust");
      this->starboard = this->node.Advertise<gz::msgs::Double>(
          prefix + "starboard_propeller_joint/cmd_thrust");
    }
    this->start = _sdf->Get<double>("start_s");
    this->stop = _sdf->Get<double>("stop_s");
    this->portThrust = _sdf->Get<double>("port_n");
    this->starboardThrust = _sdf->Get<double>("starboard_n");
    if (!(std::isfinite(this->start) && std::isfinite(this->stop) &&
        this->start >= 0 && this->stop > this->start &&
        std::isfinite(this->portThrust) && std::isfinite(this->starboardThrust)))
      throw std::runtime_error("Invalid thrust schedule");
    if (_sdf->HasElement("thrust_service"))
    {
      if (!this->directForce || !this->stepStartSchedule ||
          _sdf->HasElement("velocity_seed_time_s"))
        throw std::runtime_error("The thrust service requires direct force and step-start timing");
      this->externalThrust = true;
      if (!this->node.Advertise(_sdf->Get<std::string>("thrust_service"),
          &OpenLoopThrust::ReceiveThrust, this))
        throw std::runtime_error("Cannot advertise the thrust service");
    }
    if (_sdf->HasElement("velocity_seed_time_s"))
    {
      this->velocitySeedTime = _sdf->Get<double>("velocity_seed_time_s");
      this->seedLinear.Set(_sdf->Get<double>("velocity_seed_surge_m_s"),
          _sdf->Get<double>("velocity_seed_sway_m_s"), 0);
      this->seedAngular.Z(_sdf->Get<double>("velocity_seed_yaw_rad_s"));
      if (!std::isfinite(*this->velocitySeedTime) || *this->velocitySeedTime <= 0 ||
          !this->seedLinear.IsFinite() || !this->seedAngular.IsFinite() ||
          !this->directForce || this->portThrust != 0 || this->starboardThrust != 0)
        throw std::runtime_error("Velocity seeding requires a positive seed time and zero thrust");
    }
    this->trace.open(_sdf->Get<std::string>("trace"));
    if (!this->trace)
      throw std::runtime_error("Cannot open open-loop trace");
    if (_sdf->HasElement("frame_times"))
    {
      this->frameTimes.open(_sdf->Get<std::string>("frame_times"));
      if (!this->frameTimes)
        throw std::runtime_error("Cannot open overhead camera timestamps");
      this->frameTimes << std::setprecision(10);
      if (!this->node.Subscribe("/preview/camera_info", &OpenLoopThrust::FrameTime, this))
        throw std::runtime_error("Cannot subscribe to overhead camera");
    }
    this->trace << "time_s,x_m,y_m,z_m,yaw_rad,u_m_s,v_m_s,r_rad_s,port_request_n,starboard_request_n";
    if (this->directForce)
      this->trace << ",port_applied_n,starboard_applied_n";
    if (this->velocitySeedTime)
      this->trace << ",w_m_s,p_rad_s,q_rad_s";
    this->trace << '\n' << std::setprecision(10);
  }

  public: void PreUpdate(const gz::sim::UpdateInfo &_info,
      gz::sim::EntityComponentManager &_ecm) override
  {
    if (_info.paused) return;
    const double t = std::chrono::duration<double>(_info.simTime).count();
    const double scheduleTime = this->stepStartSchedule ?
        t - std::chrono::duration<double>(_info.dt).count() : t;
    if (this->clearVelocitySeed)
    {
      // Gazebo Sim 8 zeros these components but leaves them present.
      _ecm.RemoveComponent<gz::sim::components::LinearVelocityCmd>(this->link.Entity());
      _ecm.RemoveComponent<gz::sim::components::AngularVelocityCmd>(this->link.Entity());
      this->clearVelocitySeed = false;
    }
    if (this->velocitySeedTime && !this->velocitySeeded && t >= *this->velocitySeedTime)
    {
      this->link.SetLinearVelocity(_ecm, this->seedLinear);
      this->link.SetAngularVelocity(_ecm, this->seedAngular);
      this->clearVelocitySeed = true;
      this->velocitySeeded = true;
    }
    const bool active = scheduleTime >= this->start && scheduleTime < this->stop;
    double portRequest = active ? this->portThrust : 0;
    double starboardRequest = active ? this->starboardThrust : 0;
    if (this->externalThrust)
    {
      const std::lock_guard lock(this->commandMutex);
      const double age = scheduleTime - this->commandStamp;
      const bool fresh = active && age >= -1e-9 && age <= 0.15;
      portRequest = fresh ? this->commandPort : 0;
      starboardRequest = fresh ? this->commandStarboard : 0;
    }
    if (this->directForce)
    {
      this->ApplyThrust(_ecm, this->portLink, portRequest);
      this->ApplyThrust(_ecm, this->starboardLink, starboardRequest);
    }
    else if (active != this->active || t >= this->nextCommand)
    {
      // Repeat the held command while Transport discovers the two subscribers.
      gz::msgs::Double command;
      command.set_data(portRequest);
      this->port.Publish(command);
      command.set_data(starboardRequest);
      this->starboard.Publish(command);
      this->nextCommand = t + 0.05;
      this->active = active;
    }

    const auto velocity = this->link.WorldLinearVelocity(_ecm);
    const auto angular = this->link.WorldAngularVelocity(_ecm);
    const auto inertial = this->link.WorldInertialPose(_ecm);
    if (!velocity || !angular || !inertial) return;
    const auto pose = gz::sim::worldPose(this->link.Entity(), _ecm);
    const auto bodyV = pose.Rot().RotateVectorReverse(*velocity);
    const auto bodyW = pose.Rot().RotateVectorReverse(*angular);
    // Retain the demonstrator's hull damping independently of the thrust schedule.
    const gz::math::Vector3d drag(-8 * bodyV.X() - 2 * bodyV.X() * std::abs(bodyV.X()),
        -35 * bodyV.Y(), -350 * bodyV.Z());
    const gz::math::Vector3d moment(-65 * bodyW.X(), -65 * bodyW.Y(), -8 * bodyW.Z());
    const auto offset = pose.Rot().RotateVectorReverse(inertial->Pos() - pose.Pos());
    this->link.AddWorldWrench(_ecm, pose.Rot().RotateVector(drag),
        pose.Rot().RotateVector(moment), offset);

    if (!this->velocitySeedTime && !this->stepStartSchedule)
      this->WriteSample(t, pose, bodyV, bodyW, portRequest, starboardRequest);
    this->lastPortRequest = portRequest;
    this->lastStarboardRequest = starboardRequest;
  }

  public: void PostUpdate(const gz::sim::UpdateInfo &_info,
      const gz::sim::EntityComponentManager &_ecm) override
  {
    if (_info.paused || (!this->velocitySeedTime && !this->stepStartSchedule)) return;
    const auto velocity = this->link.WorldLinearVelocity(_ecm);
    const auto angular = this->link.WorldAngularVelocity(_ecm);
    if (!velocity || !angular) return;
    const auto pose = gz::sim::worldPose(this->link.Entity(), _ecm);
    const double t = std::chrono::duration<double>(_info.simTime).count();
    this->WriteSample(t, pose, pose.Rot().RotateVectorReverse(*velocity),
        pose.Rot().RotateVectorReverse(*angular),
        this->velocitySeedTime ? 0 : this->lastPortRequest,
        this->velocitySeedTime ? 0 : this->lastStarboardRequest);
  }

  private: void WriteSample(double t, const gz::math::Pose3d &pose,
      const gz::math::Vector3d &bodyV, const gz::math::Vector3d &bodyW,
      double portRequest, double starboardRequest)
  {
    this->trace << t << ',' << pose.Pos().X() << ',' << pose.Pos().Y() << ','
        << pose.Pos().Z() << ',' << pose.Rot().Yaw() << ',' << bodyV.X() << ','
        << bodyV.Y() << ',' << bodyW.Z() << ',' << portRequest << ','
        << starboardRequest;
    if (this->directForce)
      this->trace << ',' << portRequest << ',' << starboardRequest;
    if (this->velocitySeedTime)
      this->trace << ',' << bodyV.Z() << ',' << bodyW.X() << ',' << bodyW.Y();
    this->trace << std::endl;
  }

  private: void ApplyThrust(gz::sim::EntityComponentManager &_ecm,
      const gz::sim::Link &propeller, double force)
  {
    // The model's propeller links share a +X thrust axis.
    const auto pose = gz::sim::worldPose(propeller.Entity(), _ecm);
    const auto worldForce = pose.Rot().RotateVector({force, 0, 0});
    propeller.AddWorldWrench(_ecm, worldForce, gz::math::Vector3d::Zero);
  }

  private: void FrameTime(const gz::msgs::CameraInfo &frame)
  {
    const auto &stamp = frame.header().stamp();
    this->frameTimes << stamp.sec() + stamp.nsec() * 1e-9 << '\n';
  }

  private: bool ReceiveThrust(const gz::msgs::Vector3d &command,
      gz::msgs::Boolean &response)
  {
    // A single request delivers the port/starboard pair and its simulation time.
    const std::lock_guard lock(this->commandMutex);
    const bool valid = std::isfinite(command.x()) && std::isfinite(command.y()) &&
        std::isfinite(command.z()) && command.z() >= 0 &&
        command.z() >= this->commandStamp;
    if (valid)
    {
      this->commandPort = std::clamp(command.x(), -20.0, 40.0);
      this->commandStarboard = std::clamp(command.y(), -20.0, 40.0);
      this->commandStamp = command.z();
    }
    response.set_data(valid);
    return true;
  }

  private: std::ofstream frameTimes;
  private: gz::sim::Link link;
  private: gz::sim::Link portLink;
  private: gz::sim::Link starboardLink;
  private: bool directForce{false};
  private: bool stepStartSchedule{false};
  private: bool externalThrust{false};
  private: std::mutex commandMutex;
  private: double commandPort{0};
  private: double commandStarboard{0};
  private: double commandStamp{-1};
  private: double lastPortRequest{0};
  private: double lastStarboardRequest{0};
  private: gz::transport::Node node;
  private: gz::transport::Node::Publisher port;
  private: gz::transport::Node::Publisher starboard;
  private: std::ofstream trace;
  private: double start{0};
  private: double stop{0};
  private: double portThrust{0};
  private: double starboardThrust{0};
  private: double nextCommand{0};
  private: bool active{false};
  private: std::optional<double> velocitySeedTime;
  private: gz::math::Vector3d seedLinear;
  private: gz::math::Vector3d seedAngular;
  private: bool clearVelocitySeed{false};
  private: bool velocitySeeded{false};
};
}

GZ_ADD_PLUGIN(blueboat::OpenLoopThrust, gz::sim::System,
    blueboat::OpenLoopThrust::ISystemConfigure, blueboat::OpenLoopThrust::ISystemPreUpdate,
    blueboat::OpenLoopThrust::ISystemPostUpdate)
