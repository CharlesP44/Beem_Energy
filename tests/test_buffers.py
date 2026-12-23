"""Vue REST d'une batterie : comparaison sur le contenu courant."""

from types import SimpleNamespace

from custom_components.beem_energy.buffers import LiveBatteryView


def _coordinator(**battery):
    return SimpleNamespace(data={"batteries_by_serial": {"ABC": battery}})


def test_live_battery_view_compares_current_content():
    coordinator = _coordinator(soc=50)
    view = LiveBatteryView(coordinator, "abc")

    assert view == {"soc": 50}
    assert view != {}
    assert view == LiveBatteryView(_coordinator(soc=50), "ABC")
    assert view != LiveBatteryView(_coordinator(soc=60), "ABC")

    coordinator.data = {"batteries_by_serial": {"ABC": {"soc": 60}}}
    assert view == {"soc": 60}
