sub init()
    m.library = m.top.FindNode("library")
    m.titles = m.top.FindNode("titles")
    m.video = m.top.FindNode("video")
    m.detailTitle = m.top.FindNode("detailTitle")
    m.detailBody = m.top.FindNode("detailBody")
    m.hint = m.top.FindNode("hint")
    m.storage = CreateObject("roRegistrySection", "SimpleTvLibrary.v1")
    m.preset = ReadLibrary(ReadAsciiFile("pkg:/config/library.json"))
    m.saved = ReadLibrary(m.storage.Read("videos"))
    m.items = []
    m.playing = false
    m.linkDialog = invalid
    m.pendingLink = invalid

    m.titles.ObserveField("itemFocused", "showDetails")
    m.titles.ObserveField("itemSelected", "selectTitle")
    m.video.ObserveField("state", "onVideoState")
    setLibrary(0)
    m.titles.SetFocus(true)
end sub

sub setLibrary(index as Integer)
    m.items = []
    root = CreateObject("roSGNode", "ContentNode")
    for each item in m.preset
        appendItem(root, item)
    end for
    for each item in m.saved
        appendItem(root, item)
    end for
    add = root.CreateChild("ContentNode")
    add.title = "+ Add a video link"
    m.titles.content = root
    m.titles.jumpToItem = index
    updateDetails(index)
end sub

sub appendItem(root as Object, item as Object)
    for each existing in m.items
        if existing.url = item.url then return
    end for
    child = root.CreateChild("ContentNode")
    child.title = item.title
    m.items.Push(item)
end sub

sub showDetails(event as Object)
    updateDetails(event.GetData())
end sub

sub updateDetails(index as Integer)
    if index < 0 then return
    if index >= m.items.Count()
        m.detailTitle.text = "Add a video"
        m.detailBody.text = "Enter a direct link to an MKV, MP4, or HLS video."
    else
        item = m.items[index]
        m.detailTitle.text = item.title
        m.detailBody.text = UCase(item.format) + " video"
    end if
    m.hint.text = "Press OK to select"
end sub

sub selectTitle(event as Object)
    index = event.GetData()
    if index < 0 or m.playing then return
    if index = m.items.Count()
        showLinkDialog()
    else if index < m.items.Count()
        playVideo(m.items[index])
    end if
end sub

sub showLinkDialog()
    if m.linkDialog <> invalid then return
    dialog = CreateObject("roSGNode", "StandardKeyboardDialog")
    dialog.title = "Video link"
    dialog.message = ["Enter the HTTPS address of a video."]
    dialog.buttons = ["Save and play", "Cancel"]
    dialog.ObserveField("buttonSelected", "acceptLink")
    dialog.ObserveField("wasClosed", "afterLinkDialog")
    m.linkDialog = dialog
    m.pendingLink = invalid
    m.top.dialog = dialog
end sub

sub acceptLink(event as Object)
    if m.linkDialog = invalid then return
    if event.GetData() = 0 then m.pendingLink = RokuVideoLink(m.linkDialog.text)
    if event.GetData() = 0 and m.pendingLink = invalid
        m.linkDialog.message = ["Enter a direct HTTPS link ending in .mkv, .mp4, or .m3u8."]
        return
    end if
    m.linkDialog.close = true
end sub

sub afterLinkDialog()
    if m.linkDialog = invalid then return
    m.linkDialog = invalid
    item = m.pendingLink
    m.pendingLink = invalid
    if item = invalid
        m.titles.SetFocus(true)
        return
    end if

    for i = m.saved.Count() - 1 to 0 step -1
        if m.saved[i].url = item.url then m.saved.Delete(i)
    end for
    m.saved.Unshift(item)
    if m.saved.Count() > 8 then m.saved.Pop()
    m.storage.Write("videos", FormatJson(m.saved))
    m.storage.Flush()
    setLibrary(0)
    playVideo(item)
end sub

sub playVideo(item as Object)
    content = CreateObject("roSGNode", "ContentNode")
    content.title = item.title
    content.url = item.url
    content.streamFormat = item.format
    m.playing = true
    m.video.content = content
    m.library.visible = false
    m.video.visible = true
    m.video.SetFocus(true)
    m.video.control = "play"
end sub

sub onVideoState(event as Object)
    if not m.playing then return
    state = event.GetData()
    if state = "error"
        showLibrary("Could not play this video. Check the link and try again.")
    else if state = "finished" or state = "stopped"
        showLibrary("Press OK to select")
    end if
end sub

sub showLibrary(message as String)
    m.playing = false
    m.video.control = "stop"
    m.video.visible = false
    m.video.content = invalid
    m.library.visible = true
    m.titles.SetFocus(true)
    m.hint.text = message
end sub

function onKeyEvent(key as String, pressed as Boolean) as Boolean
    if pressed and key = "back" and m.playing
        showLibrary("Press OK to select")
        return true
    end if
    return false
end function
