Classes of `backend/` (state of the refactoring round tbkd). `Host` is archived in `rest/`.

```mermaid
classDiagram

WriteJob --> Folder
WriteJob --> TableOfContent
WriteJob --> TapeDrive
WriteJob --> Spool
ReadJob --> TapeDrive
ReadJob --> Spool
BlockSizeBenchmark --> TapeDrive
TableOfContent --> Folder
TableOfContent --> TOC_Header
TOC_Header ..> TapeDrive : vendor, model, serial, tape
Folder "1" --> "*" File
File --> FilePath
File --> Checksum
File --> Encryption
Encryption --> Key
TapeDrive --> Tape
Tape --> TapeType
Tape --> CartridgeMemory
TD_Pool "1" --> "*" TapeDrive
Spool --> Mount
Job "1" --> "*" Entry
Entry --> Command
File ..> Job : phases are Entries
TapeDrive ..> Job : steps are Entries

class Job{
    <<static>>
    + Add()
    + Run()
    + Refresh()
    + Wait()
    + Flush()
    + _asdict()
}

class Entry{
    + id : str
    + state : EntryState
    + tape : str
    + dependsOn : str
    + runlist : str
}

class Command{
    + cmd : str
    + env : dict
    + exitCode : int
    + stdout : list
}

class TapeDrive{
    + path : str
    + generic_path : str
    + wwid : str
    + state : TD_State
    + Rewind()
    + Eject()
    + Load()
    + Write()
    + Read()
    + refreshTape()
    + tapeOverride()
}

class Tape{
    + type : TapeType
    + state : E_Tape
    + write_protect : bool
    + begin_of_tape : bool
    + override : bool
    + of()
    + rewound()
    + loaded()
    + moved()
    + refusal()
}

class TapeType{
    + type : E_TapeType
    + native_capacity : int
    + native_rate : int
    + density : int
    + of()
    + detect()
}

class CartridgeMemory{
    + appName : str
    + version : str
    + fingerprint : str
}

class Mount{
    + mountpoint : str
    + size : int
    + avail : int
}

class Folder{
    + path : str
    + files : list
}

class File{
    + id : int
    + size : int
    + state : FileState
    + Validate()
    + Encrypt()
    + Write()
    + Read()
    + Decrypt()
}

class Key{
    + value : str
    + iv : str
}

class Version{
    <<static>>
    + NAME : str
    + text()
    + word()
}
```
