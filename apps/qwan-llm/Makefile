CXX      ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -pthread -I../../include
LDFLAGS  ?= -L../../build -lqwan

all: build/qwan-llm

build/qwan-llm: qwan_main.cpp qwan_actions.hpp qwan_conversation.hpp qwan_engine.hpp qwan_evidence.hpp ../../build/libqwan.a | build
	$(CXX) $(CXXFLAGS) qwan_main.cpp -o $@ $(LDFLAGS)

build:
	mkdir -p build

install: build/qwan-llm
	install -m 0755 build/qwan-llm $(DESTDIR)$(PREFIX)/bin/qwan-llm

clean:
	rm -rf build

.PHONY: all install clean
