import QtQuick


Item {
  id: root
  property bool autoPoll: true
  property string helperPath: Qt.resolvedUrl("ipc.py").toString().replace(/^file:\/\//, "")
  property string state: "loading"
  property var track: null
  property var year: null
  property string yearTrackId: ""
  property string yearAttemptId: ""
  property var albumTracks: null
  property string albumMetadataId: ""
  property string albumAttemptId: ""
  property string actionState: ""
  property string timingTrackId: ""
  property string timingContextId: ""
  property int timingGeneration: 0
  property int timingRequestGeneration: -1
  property string displayedTimingId: ""
  property var elapsed: null
  property var duration: null
  property var playing: null
  readonly property string timingLabel: "[" + formatTime(elapsed) + "/" + formatTime(duration) + "]"
  readonly property bool actionBusy: actionRequest.busy
  readonly property bool canControl: (state === "ready" || state === "idle") && !actionBusy
  readonly property string yearLabel: year === null ? "Year unknown" : String(year)
  readonly property string albumPositionLabel: "[" + formatCount(track ? track.trackNumber : null) + "/" + formatCount(albumTracks) + "]"
  readonly property string metadataLabel: track ? ((track.artist || "Artist unknown") + ' | "' + (track.title || "Track unknown") + '" | ' + (track.album || "Album unknown") + " " + albumPositionLabel + " | " + yearLabel) : stateMessage(state)


  function formatTime(value) {
    if (typeof value !== "number" || !isFinite(value) || value < 0) return "--:--"
    var seconds = Math.floor(value)
    var hours = Math.floor(seconds / 3600)
    var minutes = Math.floor(seconds / 60) % 60
    var tail = String(seconds % 60).padStart(2, "0")
    return hours ? hours + ":" + String(minutes).padStart(2, "0") + ":" + tail : minutes + ":" + tail
  }
  function formatCount(value) {
    return typeof value === "number" && isFinite(value) && Math.floor(value) === value && value > 0 && value <= 1000000 ? String(value) : "?"
  }
  function acceptAlbum(value) {
    // Counts belong to the album, not the queue or the request's former track.
    if (!track || !albumMetadataId || value.id !== track.albumId || value.id !== albumMetadataId) return
    albumTracks = value.state === "ready" && formatCount(value.albumTracks) !== "?" ? value.albumTracks : null
  }
  function lookupAlbum() {
    if (!autoPoll || !track || track.type !== 0 || !albumMetadataId || albumRequest.busy || albumAttemptId === albumMetadataId) return
    albumAttemptId = albumMetadataId
    if (!track.album || track.album.trim().length < 2 || track.album.length > 256) return
    albumRequest.start({op: "album", id: albumMetadataId, query: track.album})
  }
  function clearTiming() {
    elapsed = null; duration = null; playing = null; displayedTimingId = ""
  }
  function refreshTiming() {
    if (!autoPoll || !track || timingRequest.busy) return
    timingTrackId = track.id
    timingRequestGeneration = timingGeneration
    timingRequest.start({op: "timing", id: timingTrackId})
  }
  function acceptTiming(value, requestId, requestGeneration) {
    // The helper validates the exact player and encoded MPRIS song ID. Also
    // reject replies overtaken by track/availability transitions, even A-B-A.
    if (requestGeneration !== timingGeneration || !track || requestId !== track.id) return
    if (value.state !== "ready" || value.id !== track.id) { clearTiming(); return }
    duration = typeof value.duration === "number" && isFinite(value.duration) && value.duration > 0 ? value.duration : null
    elapsed = typeof value.elapsed === "number" && isFinite(value.elapsed) && value.elapsed >= 0 ? value.elapsed : null
    if (elapsed !== null && duration !== null) elapsed = Math.min(elapsed, duration)
    playing = typeof value.playing === "boolean" ? value.playing : null
    displayedTimingId = track.id
  }
  onTrackChanged: {
    var nextId = track ? track.id : ""
    if (nextId !== timingContextId) {
      timingContextId = nextId
      timingGeneration += 1
    }
    if (!track || track.id !== displayedTimingId) clearTiming()
  }
  Timer { interval: 1000; repeat: true; running: root.autoPoll && root.track !== null; onTriggered: root.refreshTiming() }

  function stateMessage(value) {
    var messages = {loading: "Connecting to Supersonic…", absent: "Supersonic unavailable — open the app", idle: "Supersonic — nothing queued", timeout: "Supersonic IPC timed out", "unsafe-socket": "Supersonic socket refused", "too-large": "Supersonic response too large", "invalid-query": "Supersonic metadata query invalid", "invalid-response": "Supersonic response unsupported", "ipc-error": "Supersonic request failed — check the app", "helper-error": "Supersonic helper failed"}
    return messages[value] || "Supersonic request failed"
  }

  function refresh() {
    if (!statusRequest.busy && !actionRequest.busy) statusRequest.start({op: "status"})
  }

  function acceptStatus(value) {
    state = value.state
    track = value.state === "ready" && value.track ? value.track : null
    if (!track || track.id !== yearTrackId) {
      year = null
      yearTrackId = track ? track.id : ""
    }
    if (!track) yearAttemptId = ""
    var nextAlbumId = track && track.albumId ? track.albumId : ""
    if (nextAlbumId !== albumMetadataId) {
      albumMetadataId = nextAlbumId
      albumTracks = null
      albumAttemptId = ""
    }
    lookupAlbum()
    lookupYear()
    if (track && displayedTimingId !== track.id) refreshTiming()
  }

  function lookupYear() {
    if (!autoPoll || !track || track.type !== 0 || yearRequest.busy || yearAttemptId === track.id) return
    yearAttemptId = track.id
    if (!track.title || track.title.trim().length < 2 || track.title.length > 256) return
    yearRequest.start({op: "year", id: track.id, query: track.title})
  }

  function action(op) {
    if (!canControl || (op !== "playpause" && op !== "next" && op !== "previous")) return false
    actionState = "requesting"
    return actionRequest.start({op: op})
  }
  IPCRequest {
    id: statusRequest
    helperPath: root.helperPath
    onCompleted: function(value) { root.acceptStatus(value) }
  }
  IPCRequest {
    id: timingRequest
    helperPath: root.helperPath
    onCompleted: function(value) { root.acceptTiming(value, root.timingTrackId, root.timingRequestGeneration) }
  }
  IPCRequest {
    id: yearRequest
    helperPath: root.helperPath
    onCompleted: function(value) {
      if (value.state === "ready" && root.track && value.id === root.track.id)
        root.year = value.year === null || value.year === undefined ? null : value.year
      root.lookupYear()
    }
  }
  IPCRequest {
    id: albumRequest
    helperPath: root.helperPath
    onCompleted: function(value) {
      root.acceptAlbum(value)
      root.lookupAlbum()
    }
  }
  IPCRequest {
    id: actionRequest
    helperPath: root.helperPath
    onCompleted: function(value) {
      root.actionState = value.state
      root.refresh()
    }
  }
  Timer { interval: 3000; repeat: true; running: root.autoPoll; onTriggered: root.refresh() }
  Component.onCompleted: if (autoPoll) refresh()
}
