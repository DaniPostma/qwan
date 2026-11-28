CXX      ?= g++
AR       ?= ar
CXXFLAGS ?= -std=c++17 -O3 -DNDEBUG -Iinclude -Ithird_party/onnxruntime/include -Wall -Wextra -pthread
LDFLAGS  ?= -Lthird_party/onnxruntime/lib -lonnxruntime -Wl,-rpath,'$$ORIGIN/../third_party/onnxruntime/lib'
PREFIX   ?= /usr/local

VERSION  := $(shell cat VERSION)
BUILD    := build
LIB      := $(BUILD)/libqwan.a
COMPILER := $(BUILD)/qwan-compile
BRIDGE   := $(BUILD)/qwan-engine-bridge
QBN      := compiled/qwan.qbin

.PHONY: all lib compiler bridge qbin install-sys uninstall-sys clean test example

all: lib compiler bridge

lib: $(LIB)

compiler: $(COMPILER)

$(BUILD):
	mkdir -p $(BUILD)

$(BUILD)/qwan_runtime.o: src/qwan_runtime.cpp include/qwan/qbin.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(BUILD)/qwan_neural.o: src/qwan_neural.cpp include/qwan/qbin.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(LIB): $(BUILD)/qwan_runtime.o $(BUILD)/qwan_neural.o
	$(AR) rcs $@ $^

$(BUILD)/qwan_compile.o: tools/qwan_compile.cpp include/qwan/qbin.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(BUILD)/qwan_compile_cli.o: tools/qwan_compile_cli.cpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(COMPILER): $(BUILD)/qwan_compile_cli.o $(BUILD)/qwan_compile.o $(LIB)
	$(CXX) $(CXXFLAGS) $^ -o $@ $(LDFLAGS)

$(BUILD)/qwan_engine_bridge.o: tools/qwan_engine_bridge.cpp include/qwan/qbin.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(BRIDGE): $(BUILD)/qwan_engine_bridge.o $(LIB)
	$(CXX) $(CXXFLAGS) $^ -o $@ $(LDFLAGS)

bridge: $(BRIDGE)

# Compile the whole dataset into one .qbin.
qbin: $(COMPILER)
	./$(COMPILER) --dataset dataset --out $(QBN)

# System-wide install into $(PREFIX): compiler + libqwan + headers + pkg-config/CMake.
install-sys: $(COMPILER) $(BRIDGE) $(LIB)
	mkdir -p $(DESTDIR)$(PREFIX)/bin \
	         $(DESTDIR)$(PREFIX)/lib \
	         $(DESTDIR)$(PREFIX)/lib/pkgconfig \
	         $(DESTDIR)$(PREFIX)/lib/cmake/qwan \
	         $(DESTDIR)$(PREFIX)/include/qwan \
	         $(DESTDIR)$(PREFIX)/share/qwan
	install -m 0755 $(COMPILER) $(DESTDIR)$(PREFIX)/bin/qwan-compile
	install -m 0755 $(BRIDGE) $(DESTDIR)$(PREFIX)/bin/qwan-engine-bridge
	install -m 0644 $(LIB) $(DESTDIR)$(PREFIX)/lib/libqwan.a
	install -m 0644 include/qwan/qbin.hpp $(DESTDIR)$(PREFIX)/include/qwan/qbin.hpp
	install -m 0644 include/qwan/qbin_c.h $(DESTDIR)$(PREFIX)/include/qwan/qbin_c.h
	sed -e 's|@PREFIX@|$(PREFIX)|g' -e 's|@VERSION@|$(VERSION)|g' \
	    qwan.pc.in > $(DESTDIR)$(PREFIX)/lib/pkgconfig/qwan.pc
	sed -e 's|@QWAN_PREFIX@|$(PREFIX)|g' -e 's|@QWAN_LIBDIR@|lib|g' \
	    -e 's|@QWAN_VERSION@|$(VERSION)|g' \
	    cmake/qwanConfig.cmake.in > $(DESTDIR)$(PREFIX)/lib/cmake/qwan/qwanConfig.cmake
	sed -e 's|@VERSION@|$(VERSION)|g' \
	    cmake/qwanConfigVersion.cmake.in > $(DESTDIR)$(PREFIX)/lib/cmake/qwan/qwanConfigVersion.cmake

uninstall-sys:
	rm -f $(DESTDIR)$(PREFIX)/bin/qwan-compile \
	      $(DESTDIR)$(PREFIX)/lib/libqwan.a \
	      $(DESTDIR)$(PREFIX)/lib/pkgconfig/qwan.pc \
	      $(DESTDIR)$(PREFIX)/lib/cmake/qwan/qwanConfig.cmake \
	      $(DESTDIR)$(PREFIX)/lib/cmake/qwan/qwanConfigVersion.cmake \
	      $(DESTDIR)$(PREFIX)/include/qwan/qbin.hpp \
	      $(DESTDIR)$(PREFIX)/include/qwan/qbin_c.h

example: $(LIB)
	mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) examples/embed.cpp $(LIB) -lm -o $(BUILD)/embed

test: $(COMPILER)
	chmod +x tests/smoke.sh
	./tests/smoke.sh

clean:
	rm -rf $(BUILD) $(QBN)
