TYPST ?= typst
CHARTS = assets/open-loop.pdf assets/closed-loop.pdf assets/performance.pdf assets/side-wave.pdf

.PHONY: all
all: build/lqr.pdf

build/lqr.pdf: main.typ black_angular_ncm.typ assets/plant-schematic.typ assets/controller-flow.typ assets/blueboat-top.png assets/blueboat-closeup.png assets/calm-tracking.png $(CHARTS)
	mkdir -p build
	$(TYPST) compile --root . main.typ $@

assets/open-loop.pdf: assets/data/surge-step.csv assets/data/differential-pulse.csv assets/data/free-decay.csv
assets/closed-loop.pdf: assets/data/calm-truth.csv assets/data/calm-sensors.csv
assets/performance.pdf: assets/data/performance.csv
assets/side-wave.pdf: assets/data/side-wave.csv

assets/%.pdf: assets/%.typ
	$(TYPST) compile --root . $< $@

.PHONY: figures
figures: $(patsubst assets/%.pdf,build/%.png,$(CHARTS))

build/%.png: assets/%.pdf
	mkdir -p build
	pdftoppm -r 600 -png -singlefile $< build/$*
