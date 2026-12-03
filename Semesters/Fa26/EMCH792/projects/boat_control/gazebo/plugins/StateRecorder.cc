#include <chrono>
#include <fstream>
#include <memory>
#include <vector>
#include <iomanip>
#include <stdexcept>
#include <string>

#include <gz/plugin/Register.hh>
#include <gz/sim/Link.hh>
#include <gz/sim/Model.hh>
#include <gz/sim/System.hh>
#include <gz/sim/Util.hh>

namespace coursework
{
class StateRecorder : public gz::sim::System,
                      public gz::sim::ISystemConfigure,
                      public gz::sim::ISystemPostUpdate
{
  public: void Configure(const gz::sim::Entity &model,
      const std::shared_ptr<const sdf::Element> &sdf,
      gz::sim::EntityComponentManager &ecm, gz::sim::EventManager &) override
  {
    const auto linkEntity = gz::sim::Model(model).LinkByName(ecm, "base_link");
    this->link = gz::sim::Link(linkEntity);
    if (!this->link.Valid(ecm))
      throw std::runtime_error("State recorder requires base_link");
    this->link.EnableVelocityChecks(ecm);
    const auto path = sdf->Get<std::string>("file", "state.csv").first;
    this->out.open(path);
    if (!this->out)
      throw std::runtime_error("Cannot open state output: " + path);
    this->out << std::setprecision(16)
      << "time_s,x_m,y_m,z_m,roll_rad,pitch_rad,yaw_rad,u_m_s,v_m_s,w_m_s,p_rad_s,q_rad_s,r_rad_s\n";
  }

  public: void PostUpdate(const gz::sim::UpdateInfo &info,
      const gz::sim::EntityComponentManager &ecm) override
  {
    if (info.paused || info.dt.count() <= 0) return;
    const auto worldLinear = this->link.WorldLinearVelocity(ecm);
    const auto worldAngular = this->link.WorldAngularVelocity(ecm);
    if (!worldLinear || !worldAngular) return;
    const auto pose = gz::sim::worldPose(this->link.Entity(), ecm);
    const auto euler = pose.Rot().Euler();
    const auto velocity = pose.Rot().RotateVectorReverse(*worldLinear);
    const auto rates = pose.Rot().RotateVectorReverse(*worldAngular);
    this->out << std::chrono::duration<double>(info.simTime).count();
    for (const auto &vector : {pose.Pos(), euler, velocity, rates})
      this->out << ',' << vector.X() << ',' << vector.Y() << ',' << vector.Z();
    this->out << '\n' << std::flush;
  }

  private: gz::sim::Link link;
  private: std::ofstream out;
};
}

GZ_ADD_PLUGIN(coursework::StateRecorder, gz::sim::System,
  gz::sim::ISystemConfigure, gz::sim::ISystemPostUpdate)
