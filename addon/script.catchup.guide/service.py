"""Runs once when Kodi starts, and opens the guide if that's switched on."""
import xbmc
import xbmcaddon

from resources.lib.guide import call


def run():
    if xbmcaddon.Addon().getSetting("autostart") == "false":
        return
    mon = xbmc.Monitor()
    for _ in range(120):            # wait for Kodi's home screen
        if xbmc.getCondVisibility("Window.IsVisible(home)"):
            break
        if mon.waitForAbort(0.5):
            return
    for _ in range(10):             # and for the network, which can be slow after waking
        try:
            call("status")
            break
        except Exception:
            if mon.waitForAbort(2):
                return
    xbmc.executebuiltin("RunScript(script.catchup.guide)")


run()
