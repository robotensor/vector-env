import pytest

from vector_env.skills.bin_picking import harness


def test_the_sandbox_takes_dedicated_cpus_priority_and_memory():
    argv, _ = harness.docker_argv("img", "n", {"cpus": 4, "memory": "8g", "cpuset": "4,5,10,11", "cpu_shares": 8192,
                                               "memory_reservation": "8g", "cgroup_parent": "vector-eval.slice"})
    a = " ".join(argv)
    assert "--cpus 4 --memory 8g --memory-swap 8g" in a
    assert "--cpuset-cpus 4,5,10,11" in a and "--cpu-shares 8192" in a and "--memory-reservation 8g" in a
    assert "--cgroup-parent vector-eval.slice" in a
    assert argv[-1] == "img"


def test_no_pinning_by_default():
    argv, _ = harness.docker_argv("img", "n")
    assert "--cpuset-cpus" not in argv and "--cpu-shares" not in argv and "--memory-reservation" not in argv


def test_a_bad_cpuset_is_refused():
    with pytest.raises(harness.HarnessError):
        harness.docker_argv("img", "n", {"cpuset": "4; rm -rf /"})
    with pytest.raises(harness.HarnessError):
        harness.docker_argv("img", "n", {"cgroup_parent": "a b"})
