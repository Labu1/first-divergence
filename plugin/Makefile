# Builds the compiler plugin. Needs the LLVM headers of the SAME major version
# as the clang you compile firmware with (Ubuntu: llvm-18-dev).
LLVM_CONFIG ?= llvm-config-18
LLVM_INCLUDE ?= $(shell $(LLVM_CONFIG) --includedir)
CXX ?= g++

FdivPass.so: FdivPass.cpp
	$(CXX) -std=c++17 -O2 -fPIC -shared -fno-rtti -fno-exceptions -Wall -Wextra \
	  -Wno-unused-parameter -isystem $(LLVM_INCLUDE) -D_GNU_SOURCE \
	  -D__STDC_CONSTANT_MACROS -D__STDC_FORMAT_MACROS -D__STDC_LIMIT_MACROS \
	  -o $@ $<

clean:
	rm -f FdivPass.so
.PHONY: clean
