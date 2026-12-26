"""Just enough of Kodi's Python modules to drive the guide window without Kodi."""
import json
import os
import sys
import types

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "addon", "script.catchup.guide")


class Kodi:
    """What the fake Kodi has been told to do, and how it should answer."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.settings = {"server": "", "autostart": "false", "closekodi": "false", "channels": "all", "prefer_hd": "ask"}
        self.typed, self.bars = "", []        # bars: controls added to lists
        self.did, self.notes, self.told, self.menus, self.rpc, self.heads, self.lists = [], [], [], [], [], [], []
        self.addon_version = None
        self.pick, self.yes, self.version = -1, True, "21.2 (21.2.0)"
        self.true = set()
        self.pvr = {}


kodi = Kodi()


class Control:
    def __init__(self, *a, **k):
        self.text, self.visible, self.made = "", True, a

    def setLabel(self, label="", *ignored):
        """Like Kodi's labels, takes a colour and ignores it. Only [COLOR] in the text works."""
        assert not ignored, "Kodi ignores font and colour here"
        self.text = label
    setText = setLabel

    def setVisible(self, v):
        self.visible = v

    def nothing(self, *a):
        pass
    setPosition = setWidth = setImage = setColorDiffuse = nothing


class Window:
    def __init__(self, *a):
        self.closed = False

    def addControls(self, controls):
        pass

    def close(self):
        self.closed = True

    def getProperty(self, k):
        return ""

    def setProperty(self, *a):
        pass
    clearProperty = setProperty


class ListItem:
    def __init__(self, label="", label2=""):
        self.label, self.label2, self.art, self.props = label, label2, {}, {}

    def setArt(self, art):
        self.art = art

    def setProperty(self, k, v):
        self.props[k] = v


class ListControl:
    def __init__(self):
        self.items, self.at = [], 0

    def reset(self):
        self.items = []

    def addItems(self, items):
        self.items = items

    def getSelectedPosition(self):
        return self.at


class ListDialog(Window):
    """Answers like Dialog does, from kodi.pick."""

    def getControl(self, n):
        self.list = getattr(self, "list", None) or ListControl()
        return self.list

    def setFocusId(self, n):
        pass

    def addControls(self, controls):
        kodi.bars.append(controls)

    def doModal(self):
        self.onInit()
        kodi.lists.append(self.list.items)
        self.list.at = Dialog().select(self.heading, [i.label for i in self.list.items])
        if self.list.at >= 0:
            self.onClick(50)


class Dialog:
    def notification(self, head, msg, *a):
        kodi.notes.append(msg)

    def ok(self, head, msg):
        kodi.notes.append(msg)
        kodi.told.append(msg)

    def input(self, head):
        return kodi.typed

    def yesno(self, head, msg):
        kodi.notes.append(msg)
        return kodi.yes

    def contextmenu(self, options):
        """Picks by position, or by name from a list of names to choose in turn."""
        kodi.menus.append(options)
        if isinstance(kodi.pick, list):
            want = kodi.pick.pop(0) if kodi.pick else None
            if want is None:
                return -1
            return next(i for i, o in enumerate(options) if o.startswith(want))
        return kodi.pick

    def select(self, head, options):
        kodi.heads.append(head)
        return self.contextmenu(options)


class Busy:
    def create(self, *a):
        pass

    def close(self):
        pass


class Monitor:
    def waitForAbort(self, n):
        return False

    def abortRequested(self):
        return False


class Addon:
    def getAddonInfo(self, k):
        if k == "version":
            with open(os.path.join(ROOT, "addon.xml")) as f:
                return kodi.addon_version or f.read().split('" version="')[1].split('"')[0]
        return ROOT

    def getSetting(self, k):
        return kodi.settings[k]

    def setSetting(self, k, v):
        kodi.settings[k] = v

    def openSettings(self):
        kodi.did.append("settings")


def json_rpc(text):
    q = json.loads(text)
    kodi.rpc.append(q)
    return json.dumps({"id": 1, "result": kodi.pvr.get(q["method"], {})})


def install():
    xbmc, gui, addon = (types.ModuleType(n) for n in ("xbmc", "xbmcgui", "xbmcaddon"))
    xbmc.LOGERROR, xbmc.log, xbmc.sleep, xbmc.Monitor = 4, lambda *a: None, lambda n: None, Monitor
    xbmc.getCondVisibility = lambda c: c in kodi.true
    xbmc.getInfoLabel = lambda n: kodi.version
    xbmc.executebuiltin = lambda c: kodi.did.append(c)
    xbmc.executeJSONRPC = json_rpc
    gui.ControlImage = gui.ControlLabel = gui.ControlTextBox = Control
    gui.WindowXML = gui.Window = Window
    gui.WindowXMLDialog, gui.ListItem = ListDialog, ListItem
    gui.Dialog, gui.DialogProgress, gui.NOTIFICATION_INFO = Dialog, Busy, "info"
    addon.Addon = Addon
    sys.modules.update(xbmc=xbmc, xbmcgui=gui, xbmcaddon=addon)
    sys.path.insert(0, ROOT)
