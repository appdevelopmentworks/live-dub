from types import SimpleNamespace

from livedub import gpu
from livedub.check import check_gpu

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                6400.
Pages active:                            400000.
Pages wired down:                        128000.
Pages purgeable:                          64000.
"Translation faults":                 123456789.
Anonymous pages:                         576000.
Pages stored in compressor:              999999.
Pages occupied by compressor:             64000.
"""


def mac(monkeypatch, memsize="25769803776"):
    said = {("sysctl", "-n", "machdep.cpu.brand_string"): "Apple M2\n", ("sysctl", "-n", "hw.memsize"): memsize + "\n",
            ("sw_vers", "-productVersion"): "15.7\n", ("vm_stat",): VM_STAT}
    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setattr(gpu.subprocess, "run", lambda cmd, **k: SimpleNamespace(stdout=said[tuple(cmd)]))


def test_memory_of_a_mac(monkeypatch):
    """Mac は GPU とほかのアプリが同じメモリを分け合うので、全体の使用量を見る。"""
    mac(monkeypatch)
    # （576000 − 64000 ＋ 128000 ＋ 64000）× 16KB
    assert gpu.gpu_info() == gpu.GpuInfo("Apple M2", "macOS 15.7", 24576, 11000)


def test_check_on_a_mac_does_not_ask_for_nvidia(config, monkeypatch):
    mac(monkeypatch)
    items = check_gpu(config)
    assert [i.status for i in items] == ["ok"] and "Apple M2" in items[0].detail and "13.3 / 24.0 GB" in items[0].detail
