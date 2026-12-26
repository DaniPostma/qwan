CXX      ?= g++
AR       ?= ar

CXXFLAGS ?= -O3 -DNDEBUG
CXXSTD   := -std=c++17
WARN     := -Wall -Wextra
CPPFLAGS ?= -Iinclude
LDLIBS   ?= -pthread

PREFIX   ?= /usr/local
DESTDIR  ?=
VERSION  := $(shell cat VERSION)

BUILD    := build
OBJ      := $(BUILD)/obj
LIB      := $(BUILD)/libqwan.a
COMPILER := $(BUILD)/qwan-compile
RUN      := $(BUILD)/qwan-run
QBN      := compiled/qwan.qbin

# Library sources: everything under the shared format/compiler/runtime/training
# modules, excluding executable entry points (main.cpp / *_main.cpp).
LIB_SRCS := $(sort $(filter-out %/main.cpp %_main.cpp, $(wildcard \
	src/qbin/*.cpp src/qbin/*/*.cpp src/qbin/*/*/*.cpp \
	src/tokenizer/*.cpp src/tokenizer/*/*.cpp \
	src/compiler/frontend/*.cpp src/compiler/ir/*.cpp src/compiler/backend/*.cpp \
	src/runtime/dense/*.cpp src/runtime/ops/*.cpp \
	src/runtime/attention/*.cpp src/runtime/loader/*.cpp \
	src/train/*.cpp src/train/*/*.cpp)))

COMPILER_SRCS := $(sort $(filter %/main.cpp %_main.cpp, $(wildcard \
	src/compiler/*.cpp src/compiler/*/*.cpp)))

RUN_SRCS := $(sort $(wildcard \
	src/runtime/main.cpp src/runtime/*_main.cpp src/runtime/*/main.cpp \
	src/runtime/cli/*.cpp src/runtime/bridge/*.cpp))

LIB_OBJS      := $(patsubst %.cpp,$(OBJ)/%.o,$(LIB_SRCS))
COMPILER_OBJS := $(patsubst %.cpp,$(OBJ)/%.o,$(COMPILER_SRCS))
RUN_OBJS      := $(patsubst %.cpp,$(OBJ)/%.o,$(RUN_SRCS))

.PHONY: all lib compiler run qbin test clean install-sys uninstall-sys example

all: lib compiler run

lib: $(LIB)

compiler: $(COMPILER)

run: $(RUN)

$(BUILD):
	mkdir -p $(BUILD)

$(OBJ)/%.o: %.cpp | $(BUILD)
	@mkdir -p $(dir $@)
	$(CXX) $(CXXSTD) $(CXXFLAGS) $(WARN) $(CPPFLAGS) -pthread -c $< -o $@

$(LIB): $(LIB_OBJS) | $(BUILD)
	@if [ -z "$(LIB_OBJS)" ]; then \
		echo "no library sources found under src/qbin, src/tokenizer, src/compiler, src/runtime, src/train" >&2; \
		exit 1; \
	fi
	$(AR) rcs $@ $(LIB_OBJS)

$(COMPILER): $(COMPILER_OBJS) $(LIB) | $(BUILD)
	@if [ -z "$(COMPILER_OBJS)" ]; then \
		echo "no qwan-compile entry point found under src/compiler (expected main.cpp or *_main.cpp)" >&2; \
		exit 1; \
	fi
	$(CXX) $(CXXSTD) $(CXXFLAGS) $(LDLIBS) $(COMPILER_OBJS) $(LIB) -o $@

$(RUN): $(RUN_OBJS) $(LIB) | $(BUILD)
	@if [ -z "$(RUN_OBJS)" ]; then \
		echo "no qwan-run entry point found under src/runtime (expected main.cpp, *_main.cpp, cli/ or bridge/)" >&2; \
		exit 1; \
	fi
	$(CXX) $(CXXSTD) $(CXXFLAGS) $(LDLIBS) $(RUN_OBJS) $(LIB) -o $@

# Compile the dataset into a qbin v2 bank.
qbin: $(COMPILER)
	mkdir -p $(dir $(QBN))
	./$(COMPILER) --dataset dataset --out $(QBN)

test: $(COMPILER) $(RUN)
	@if [ -x tests/smoke.sh ]; then \
		./tests/smoke.sh; \
	else \
		echo "tests/smoke.sh not present yet; skipping tests"; \
	fi

example: $(LIB)
	@if [ -f examples/embed.cpp ]; then \
		mkdir -p $(BUILD); \
		$(CXX) $(CXXSTD) $(CXXFLAGS) $(CPPFLAGS) $(LDLIBS) examples/embed.cpp $(LIB) -o $(BUILD)/embed; \
	else \
		echo "examples/embed.cpp not present yet; nothing to build"; \
	fi

install-sys: $(LIB) $(COMPILER) $(RUN)
	mkdir -p $(DESTDIR)$(PREFIX)/bin \
	         $(DESTDIR)$(PREFIX)/lib \
	         $(DESTDIR)$(PREFIX)/lib/pkgconfig \
	         $(DESTDIR)$(PREFIX)/lib/cmake/qwan \
	         $(DESTDIR)$(PREFIX)/include \
	         $(DESTDIR)$(PREFIX)/share/qwan
	install -m 0755 $(COMPILER) $(DESTDIR)$(PREFIX)/bin/qwan-compile
	install -m 0755 $(RUN) $(DESTDIR)$(PREFIX)/bin/qwan-run
	install -m 0644 $(LIB) $(DESTDIR)$(PREFIX)/lib/libqwan.a
	@if [ -d include/qbin ]; then \
		cp -R include/qbin $(DESTDIR)$(PREFIX)/include/; \
	fi
	sed -e 's|@PREFIX@|$(PREFIX)|g' -e 's|@VERSION@|$(VERSION)|g' \
	    qwan.pc.in > $(DESTDIR)$(PREFIX)/lib/pkgconfig/qwan.pc
	sed -e 's|@QWAN_PREFIX@|$(PREFIX)|g' -e 's|@QWAN_LIBDIR@|lib|g' \
	    -e 's|@QWAN_VERSION@|$(VERSION)|g' \
	    cmake/qwanConfig.cmake.in > $(DESTDIR)$(PREFIX)/lib/cmake/qwan/qwanConfig.cmake
	sed -e 's|@VERSION@|$(VERSION)|g' \
	    cmake/qwanConfigVersion.cmake.in > $(DESTDIR)$(PREFIX)/lib/cmake/qwan/qwanConfigVersion.cmake

uninstall-sys:
	rm -f $(DESTDIR)$(PREFIX)/bin/qwan-compile \
	      $(DESTDIR)$(PREFIX)/bin/qwan-run \
	      $(DESTDIR)$(PREFIX)/lib/libqwan.a \
	      $(DESTDIR)$(PREFIX)/lib/pkgconfig/qwan.pc \
	      $(DESTDIR)$(PREFIX)/lib/cmake/qwan/qwanConfig.cmake \
	      $(DESTDIR)$(PREFIX)/lib/cmake/qwan/qwanConfigVersion.cmake
	rm -rf $(DESTDIR)$(PREFIX)/include/qbin

clean:
	rm -rf $(BUILD) $(QBN)
