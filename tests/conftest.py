import os
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples/f407-discovery"
PLATFORM = "platforms/boards/stm32f4_discovery.repl"
ARCH = ["--target=arm-none-eabi", "-mcpu=cortex-m4", "-mthumb", "-mfloat-abi=soft"]


def need(*tools):
    for t in tools:
        if not shutil.which(t):
            pytest.skip(f"{t} is not installed")


@pytest.fixture(scope="session")
def plugin():
    need("clang", "ld.lld")
    so = ROOT / "plugin/FdivPass.so"
    if not so.exists():
        pytest.skip("build the plugin first: make -C plugin")
    return so


@pytest.fixture(scope="session")
def renode():
    exe = os.environ.get("RENODE") or shutil.which("renode")
    if not exe:
        pytest.skip("Renode is not installed (set RENODE)")
    return exe


@pytest.fixture(scope="session")
def demo_elf(plugin, tmp_path_factory):
    need("make")
    out = tmp_path_factory.mktemp("demo")
    subprocess.run(["make", "-C", DEMO, f"BUILD={out}"], check=True, capture_output=True)
    return out / "demo.elf"
