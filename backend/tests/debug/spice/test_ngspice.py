"""The ngspice runner (``ngspice``), with a shell script in place of the
ngspice binary."""


def _script(tmp_path, body: str) -> str:
    path = tmp_path / "ngspice"
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return str(path)


async def test_ngspice_runner_reads_wrdata_and_falls_back_to_none(tmp_path):
    from app.features.debug.spice.ngspice import Ngspice

    ok = _script(tmp_path, 'test "$1" = -b && test -f "$2" && echo " 0 0" > out.txt\n')
    assert await Ngspice(binary=ok).run("* deck\n") == " 0 0\n"
    failing = _script(tmp_path, "echo boom; exit 1\n")
    assert await Ngspice(binary=failing).run("* deck\n") is None
    assert await Ngspice(binary=str(tmp_path / "missing")).run("* deck\n") is None
    slow = _script(tmp_path, "exec sleep 5\n")
    assert await Ngspice(binary=slow, timeout_s=0.2).run("* deck\n") is None
