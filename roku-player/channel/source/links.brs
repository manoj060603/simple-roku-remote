function RokuVideoLink(rawUrl as String) as Dynamic
    url = rawUrl.Trim()
    if Len(url) > 1024 then return invalid

    ' Require a regular HTTPS URL with a hostname and a path.
    matcher = CreateObject("roRegex", "^https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]{1,5})?/[^[:space:]#]+$", "i")
    if not matcher.IsMatch(url) then return invalid

    path = url
    question = Instr(1, url, "?")
    if question > 0 then path = Left(url, question - 1)

    lowerPath = LCase(path)
    format = ""
    suffix = ""
    if Right(lowerPath, 4) = ".mkv"
        format = "mkv"
        suffix = ".mkv"
    else if Right(lowerPath, 4) = ".mp4"
        format = "mp4"
        suffix = ".mp4"
    else if Right(lowerPath, 5) = ".m3u8"
        format = "hls"
        suffix = ".m3u8"
    else
        return invalid
    end if

    pieces = path.Split("/")
    filename = pieces[pieces.Count() - 1]
    stem = Left(filename, Len(filename) - Len(suffix))
    if Len(stem) = 0 then return invalid
    stem = stem.Replace("%20", " ").Replace("_", " ")
    if Len(stem) > 70 then stem = Left(stem, 67) + "..."
    return { title: stem, url: url, format: format }
end function

function ReadLibrary(raw as String) as Object
    result = []
    if Len(raw) = 0 or Len(raw) > 10000 then return result

    rows = ParseJson(raw)
    if type(rows) <> "roArray" then return result
    for each row in rows
        if type(row) = "roAssociativeArray" and IsLibraryString(row.url)
            item = RokuVideoLink(row.url)
            if item <> invalid
                if IsLibraryString(row.title)
                    title = row.title.Trim()
                    if Len(title) > 0 then item.title = Left(title, 74)
                end if
                result.Push(item)
                if result.Count() = 8 then exit for
            end if
        end if
    end for
    return result
end function

function IsLibraryString(value as Dynamic) as Boolean
    valueType = LCase(type(value))
    return valueType = "string" or valueType = "rostring"
end function
