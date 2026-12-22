from __future__ import annotations

from director.interfaces import Address


async def test_lists_the_host_addresses(setup_cli, make_deps):
    deps = make_deps(host_addresses=lambda: [Address("192.168.1.10", 24, "eth0"), Address("10.0.0.5", 16, "eth1")])

    run = await setup_cli("interfaces", "--json", deps=deps)

    assert run.code == 0
    assert run.json["data"]["interfaces"] == [
        {"ip": "192.168.1.10", "prefix": 24, "interface": "eth0"},
        {"ip": "10.0.0.5", "prefix": 16, "interface": "eth1"},
    ]


async def test_no_lan_address_is_a_problem_with_a_fix(setup_cli, make_deps):
    run = await setup_cli("interfaces", "--json", deps=make_deps(host_addresses=lambda: []))

    assert run.code == 2 and run.json["error"]["code"] == "no_lan_address"
    assert run.json["error"]["fix"]
