#!/usr/bin/env python3
"""Native headless Quickshell + real helper/UNIX fixture, never live acceptance."""
import base64
import json
import os
from pathlib import Path
import shutil
import socketserver
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parents[3]
with tempfile.TemporaryDirectory(prefix='s-qml-') as td:
    fixture = Path(td)
    runtime = fixture/'runtime'
    runtime.mkdir(mode=0o700)
    shutil.copytree(ROOT/'shell/plugins/supersonic', fixture/'plugin')
    for name in ('Ui', 'Commons'):
        (fixture/name).symlink_to((ROOT/'shell')/name, target_is_directory=True)
    (fixture/'bin').mkdir()
    (fixture/'bin/hyprctl').write_text('#!/bin/sh\nprintf \'int: 0\\n\'\n')
    (fixture/'bin/hyprctl').chmod(0o755)
    timing_snapshot = {'type':'a{sv}', 'data':[{
        'Metadata': {'type':'a{sv}', 'data':{
            'mpris:trackid': {'type':'o','data':'/Supersonic/Track/' + base64.b32encode(b'fixture').decode().replace('=', '0')},
            'mpris:length': {'type':'x','data':217000000}}},
        'Position': {'type':'x','data':61800000},
        'PlaybackStatus': {'type':'s','data':'Playing'}}]}
    timing_calls = fixture/'timing-calls'
    (fixture/'bin/busctl').write_text('#!/usr/bin/env python3\nwith open(' + repr(str(timing_calls)) + ', "a") as f: f.write("timing\\n")\nprint(' + repr(json.dumps(timing_snapshot)) + ')\n')
    (fixture/'bin/busctl').chmod(0o755)
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args): pass
        def do_GET(self):
            parsed = urlsplit(self.path)
            params = parse_qs(parsed.query)
            calls.append((parsed.path, params))
            data = None
            if parsed.path == '/current_track':
                data = {'Type':0, 'ID':'fixture', 'Name':'Fixture song', 'Artists':['日本 Artist'], 'Album':'Album', 'AlbumID':'album', 'TrackNumber':3}
            elif parsed.path == '/transport/search-track':
                q = params.get('s', [''])[0]
                data = [{'ID': 'fixture' if q == 'Fixture song' else q, 'Title': 'Fixture song', 'ArtistNames':['日本 Artist'], 'Album':'Album', 'Year':2001}]
            elif parsed.path == '/transport/search-album':
                data = [{'ID':'album', 'Name':'Album', 'TrackCount':12}]
            self.send_response(200); self.end_headers()
            try: self.wfile.write(json.dumps({'data': data, 'error':''}).encode())
            except BrokenPipeError: pass
    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True
    server = Server(str(runtime/'supersonic.sock'), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (fixture/'shell.qml').write_text('''import QtQuick
import Quickshell
import "plugin" as Music
ShellRoot {
  id: root
  property int step: 0
  function containsPlainLabel(item, expected) {
    if (item.text === expected && item.textFormat === Text.PlainText) return true
    var children = item.children || []
    for (var i = 0; i < children.length; i++) {
      if (containsPlainLabel(children[i], expected)) return true
    }
    return false
  }
  QtObject {
    id: fixtureBar
    property bool vertical: false
    property int barSize: 32
    property string position: "top"
    property color barForeground: "white"
    property color foreground: "white"
    property string fontFamily: "sans-serif"
    function showTooltip(owner, text) {}
    function hideTooltip(owner) {}
  }
  FloatingWindow {
    visible: true
    implicitWidth: 1600
    implicitHeight: 80
    Music.BarWidget { id: widget; bar: fixtureBar; music.autoPoll: false }
  }
  Music.Service { id: service; autoPoll: false }
  Component.onCompleted: {
    if (widget.visible || widget.implicitWidth !== 0 || widget.implicitHeight !== 0)
      throw new Error("closed/loading app still occupies the bar")
    widget.music.acceptStatus({state:"ready",track:{id:"presence",title:"Present",type:1}})
    if (!widget.visible || widget.implicitWidth <= 0) throw new Error("open app did not reappear: " + JSON.stringify({visible:widget.visible,width:widget.implicitWidth,height:widget.implicitHeight,state:widget.music.state}))
    widget.music.acceptStatus({state:"absent"})
    if (widget.visible || widget.implicitWidth !== 0 || widget.implicitHeight !== 0)
      throw new Error("closed app retained icon/space")
    fixtureBar.vertical = true
    if (widget.visible || widget.implicitWidth !== 0 || widget.implicitHeight !== 0)
      throw new Error("closed app still occupies vertical bar")
    fixtureBar.vertical = false
    widget.music.acceptStatus({state:"idle"})
    if (!widget.visible || widget.implicitWidth <= 0) throw new Error("running idle app lost transport widget")
    for (var unavailable of ["timeout", "unsafe-socket", "invalid-response", "helper-error", "loading"]) {
      widget.music.acceptStatus({state:unavailable})
      if (widget.visible || widget.implicitWidth !== 0) throw new Error("unavailable indicator still on bar")
    }
    widget.music.acceptStatus({state:"ready",track:{id:"presence",title:"Present",type:1}})
    if (!widget.visible) throw new Error("app restart did not restore widget")
    if (widget.librarySearch !== undefined || widget.popupOpen !== undefined || widget.open !== undefined)
      throw new Error("removed library popup is still reachable")
    if (service.setQuery !== undefined || service.select !== undefined || service.searchNow !== undefined)
      throw new Error("removed library service API remains")
    if (service.action("play") || service.action("search")) throw new Error("removed operations still dispatched")
    if (service.timingLabel === undefined || typeof service.acceptTiming !== "function")
      throw new Error("decoded exact-track timing feature missing")
    if (widget.maxLabelWidth < 700) throw new Error("music bar still unnecessarily narrow")
    service.acceptStatus({state:"ready", track:{id:"timing", title:"Timing", type:1}})
    service.acceptTiming({state:"ready",id:"timing",elapsed:61.8,duration:217,playing:false}, "timing", service.timingGeneration)
    if (service.metadataLabel !== 'Artist unknown | "Timing" | Album unknown [?/?] | Year unknown')
      throw new Error("song title not quoted")
    widget.music.acceptStatus({state:"ready", track:{id:"timing", title:"Timing", type:1}})
    widget.music.acceptTiming({state:"ready",id:"timing",elapsed:61.8,duration:217,playing:false}, "timing", widget.music.timingGeneration)
    if (!root.containsPlainLabel(widget, 'Artist unknown | "Timing" | Album unknown [?/?] | Year unknown | [1:01/3:37]'))
      throw new Error("actual bar label missing quoted title/bracketed timing")
    console.log("SUPERSONIC_FORMAT_PASS")
    if (service.timingLabel !== "[1:01/3:37]" || service.playing !== false) throw new Error("MPRIS seconds/paused state")
    if (service.formatTime(null) !== "--:--" || service.formatTime(NaN) !== "--:--" || service.formatTime(-1) !== "--:--")
      throw new Error("unknown time fabricated")
    if (service.formatTime(3601) !== "1:00:01" || service.formatTime(0) !== "0:00") throw new Error("time formatting")
    service.acceptTiming({state:"ready",id:"timing",elapsed:500,duration:217,playing:true}, "timing", service.timingGeneration)
    if (service.elapsed !== 217) throw new Error("position not clamped to duration")
    service.acceptTiming({state:"timing-unknown",id:"timing"}, "timing", service.timingGeneration)
    if (service.timingLabel !== "[--:--/--:--]" || service.playing !== null) throw new Error("unknown timing retained")
    service.acceptStatus({state:"ready",track:{id:"other-track",title:"Other",type:1}})
    service.acceptTiming({state:"ready",id:"timing",elapsed:61,duration:217,playing:true}, "timing", service.timingGeneration)
    if (service.elapsed !== null) throw new Error("stale timing accepted")
    var metadata = {state:"ready", track:{id:"one", title:"日本 <b>literal</b>", artist:"Artist", album:"Album", type:1, year:null}}
    service.acceptStatus(metadata)
    widget.music.acceptStatus(metadata)
    if (service.track.title !== "日本 <b>literal</b>" || service.year !== null) throw new Error("metadata")
    if (service.metadataLabel !== 'Artist | "日本 <b>literal</b>" | Album [?/?] | Year unknown'
        || service.timingLabel !== "[--:--/--:--]")
      throw new Error("literal title or unknown timing changed")
    if (!root.containsPlainLabel(widget, 'Artist | "日本 <b>literal</b>" | Album [?/?] | Year unknown | [--:--/--:--]'))
      throw new Error("bar did not preserve literal Unicode title/unknown timing")
    service.acceptStatus({state:"ready", track:{id:"counted", albumId:"album-one", artist:"Artist", title:"Song", album:"Album", trackNumber:3, type:1}})
    widget.music.acceptStatus({state:"ready", track:{id:"counted", albumId:"album-one", artist:"Artist", title:"Song", album:"Album", trackNumber:3, type:1}})
    service.acceptAlbum({state:"ready", id:"album-one", albumTracks:12})
    widget.music.acceptAlbum({state:"ready", id:"album-one", albumTracks:12})
    service.year = 2001
    widget.music.year = 2001
    if (service.metadataLabel !== 'Artist | "Song" | Album [3/12] | 2001') throw new Error("album count placement")
    if (!root.containsPlainLabel(widget, 'Artist | "Song" | Album [3/12] | 2001 | [--:--/--:--]')) throw new Error("visible album position")
    service.acceptStatus({state:"ready", track:{id:"next-song", albumId:"album-one", title:"Next", trackNumber:4, type:1}})
    if (service.albumPositionLabel !== "[4/12]") throw new Error("same-album count lost")
    service.acceptStatus({state:"ready", track:{id:"new-album-song", albumId:"album-two", title:"Other", trackNumber:1, type:1}})
    service.acceptAlbum({state:"ready", id:"album-one", albumTracks:12})
    if (service.albumPositionLabel !== "[1/?]") throw new Error("stale album count accepted")
    for (var badCount of [true, 0, -1, 1.5, "12", 1000001, null]) {
      service.acceptAlbum({state:"ready", id:"album-two", albumTracks:badCount})
      if (service.albumPositionLabel !== "[1/?]") throw new Error("invalid count accepted")
    }
    console.log("SUPERSONIC_ALBUM_POSITION_PASS")
    service.acceptStatus({state:"absent"})
    if (service.track !== null || service.canControl) throw new Error("absent metadata retained")
    service.autoPoll = true
    service.refresh()
    widget.music.acceptStatus({state:"absent"})
    widget.music.autoPoll = true
    console.log("SUPERSONIC_QML_DATA_PASS")
  }
  Timer {
    interval: 50; repeat: true; running: root.step < 10
    onTriggered: {
      if (root.step === 0 && service.state === "ready" && service.year === 2001 && service.albumTracks === 12 && service.track.trackNumber === 3 && service.timingLabel === "[1:01/3:37]") {
        service.action("playpause"); root.step = 1
      } else if (root.step === 1 && service.actionState === "requested") {
        service.action("next"); root.step = 2
      } else if (root.step === 2 && service.actionState === "requested") {
        service.action("previous"); root.step = 3
      } else if (root.step === 3 && service.actionState === "requested") {
        console.log("SUPERSONIC_QML_FLOW_PASS")
        root.step = 10
      }
    }
  }
  Timer {
    interval: 50; repeat: true; running: true
    onTriggered: {
      if (root.step === 10 && widget.visible && widget.music.track && widget.music.track.id === "fixture"
          && widget.music.timingLabel === "[1:01/3:37]") {
        console.log("SUPERSONIC_QML_REAPPEAR_PASS")
        root.step = 11
        running = false
      }
    }
  }
  Timer { interval: 1500; running: root.step === 11; onTriggered: Qt.quit() }
}
''')
    env = os.environ.copy()
    for k in ('DISPLAY', 'WAYLAND_DISPLAY', 'HYPRLAND_INSTANCE_SIGNATURE', 'DBUS_SESSION_BUS_ADDRESS', 'QS_CONFIG_PATH', 'QS_CONFIG_NAME', 'QS_MANIFEST'):
        env.pop(k, None)
    env.update(HOME=str(fixture), OMARCHY_PATH=str(ROOT), XDG_CONFIG_HOME=str(fixture/'config'), XDG_RUNTIME_DIR=str(runtime), XDG_CACHE_HOME=str(fixture/'cache'), XDG_STATE_HOME=str(fixture/'state'), QT_QPA_PLATFORM='offscreen', QT_QPA_PLATFORMTHEME='', QT_STYLE_OVERRIDE='Fusion', QT_QUICK_CONTROLS_STYLE='Basic')
    env['PATH'] = str(fixture/'bin') + ':' + env['PATH']
    env['DBUS_SESSION_BUS_ADDRESS'] = 'unix:path=' + str(fixture/'no-session-bus')
    try:
        try:
            run = subprocess.run(['/usr/bin/qs', '-p', str(fixture), '--no-color'], env=env, text=True, capture_output=True, timeout=8)
            output = run.stdout + run.stderr
            assert run.returncode == 0, (run.returncode, output)
        except subprocess.TimeoutExpired as exc:
            output = (exc.stdout or b'').decode() + (exc.stderr or b'').decode()
            raise AssertionError('Supersonic QML fixture did not complete before deadline: ' + output) from exc
        print(output)
        assert 'SUPERSONIC_FORMAT_PASS' in output
        assert 'SUPERSONIC_QML_DATA_PASS' in output
        assert 'SUPERSONIC_QML_FLOW_PASS' in output
        assert 'SUPERSONIC_QML_REAPPEAR_PASS' in output, 'hidden widget did not poll and reappear'
        assert 'Failed to load' not in output and 'Error:' not in output
        assert 'Binding loop detected' not in output, 'widget geometry contains a binding loop'
        allowed = {'/current_track', '/transport/search-track', '/transport/search-album', '/transport/playpause', '/transport/next', '/transport/previous'}
        assert all(path in allowed for path, params in calls), calls
        assert all(params == {'s':['Fixture song']} for path, params in calls if path == '/transport/search-track'), 'Only exact-track year metadata lookup may search'
        assert all(params == {'s':['Album']} for path, params in calls if path == '/transport/search-album'), 'Only current exact-album metadata may search'
        assert sum(path == '/transport/search-album' for path, params in calls) == 2, 'one album lookup per service, not per polling tick'
        assert 'SUPERSONIC_ALBUM_POSITION_PASS' in output
        for op in ('playpause','next','previous'):
            assert ('/transport/'+op, {}) in calls
        assert len(timing_calls.read_text().splitlines()) >= 3, 'one-second timing refresh did not recur'
        print('Native primitives loaded; real QML → stdin JSON → UNIX IPC status/year/transport flows passed; library APIs absent.')
    finally:
        server.shutdown(); server.server_close(); thread.join()
print('Headless fixture only; rendered/live acceptance not observed.')
