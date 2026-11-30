"""Static knowledge about PowerShell and cmd commands used by ``shell_risk``.

All names are case-folded. Aliases follow Windows PowerShell 5.1 (where
``curl``/``wget`` are ``Invoke-WebRequest`` and ``sc`` is ``Set-Content``);
the analyser also considers the native-program meaning where it differs.
"""

from __future__ import annotations

ALIASES: dict[str, str] = {
    **dict.fromkeys(
        ("ri", "rm", "rmdir", "rd", "del", "erase", "remove-item"), "remove-item"
    ),
    **dict.fromkeys(("rni", "ren", "rename"), "rename-item"),
    **dict.fromkeys(("mi", "mv", "move"), "move-item"),
    **dict.fromkeys(("cpi", "cp", "copy", "xcopy", "robocopy"), "copy-item"),
    **dict.fromkeys(("ac",), "add-content"),
    **dict.fromkeys(("ni", "md", "mkdir"), "new-item"),
    **dict.fromkeys(("iex",), "invoke-expression"),
    **dict.fromkeys(("iwr", "curl", "wget"), "invoke-webrequest"),
    **dict.fromkeys(("irm",), "invoke-restmethod"),
    **dict.fromkeys(("saps", "start"), "start-process"),
    **dict.fromkeys(("sp",), "set-itemproperty"),
    **dict.fromkeys(("rp",), "remove-itemproperty"),
    **dict.fromkeys(("gci", "ls", "dir"), "get-childitem"),
    **dict.fromkeys(("gc", "cat", "type"), "get-content"),
    **dict.fromkeys(("gi",), "get-item"),
    **dict.fromkeys(("echo", "write"), "write-output"),
    **dict.fromkeys(("ii",), "invoke-item"),
    **dict.fromkeys(("icm",), "invoke-command"),
    **dict.fromkeys(("kill", "spps", "taskkill"), "stop-process"),
    **dict.fromkeys(("spsv",), "stop-service"),
    **dict.fromkeys(("cd", "chdir", "sl"), "set-location"),
    **dict.fromkeys(("pushd",), "push-location"),
    **dict.fromkeys(("popd",), "pop-location"),
    **dict.fromkeys(("%", "foreach"), "foreach-object"),
    **dict.fromkeys(("?", "where"), "where-object"),
    **dict.fromkeys(("sls",), "select-string"),
    **dict.fromkeys(("select",), "select-object"),
    **dict.fromkeys(("sort",), "sort-object"),
    **dict.fromkeys(("measure",), "measure-object"),
    **dict.fromkeys(("ft",), "format-table"),
    **dict.fromkeys(("fl",), "format-list"),
    **dict.fromkeys(("fw",), "format-wide"),
    **dict.fromkeys(("tee",), "tee-object"),
    **dict.fromkeys(("clc",), "clear-content"),
    **dict.fromkeys(("cli",), "clear-item"),
    **dict.fromkeys(("clp",), "clear-itemproperty"),
    **dict.fromkeys(("sal", "nal", "new-alias"), "set-alias"),
    **dict.fromkeys(("epcsv",), "export-csv"),
    **dict.fromkeys(("ogv",), "out-gridview"),
    **dict.fromkeys(("gps", "ps"), "get-process"),
    **dict.fromkeys(("gsv",), "get-service"),
    **dict.fromkeys(("gwmi",), "get-wmiobject"),
    **dict.fromkeys(("rwmi",), "remove-wmiobject"),
    **dict.fromkeys(("swmi",), "set-wmiinstance"),
    **dict.fromkeys(("gcim",), "get-ciminstance"),
    **dict.fromkeys(("rcim",), "remove-ciminstance"),
    **dict.fromkeys(("ncim",), "new-ciminstance"),
    **dict.fromkeys(("powershell", "pwsh", "powershell_ise"), "powershell"),
    **dict.fromkeys(("bash", "wsl", "sh"), "bash"),
    **dict.fromkeys(("cls", "clear"), "clear-host"),
    **dict.fromkeys(("h", "history", "ghy"), "get-history"),
    **dict.fromkeys(("r", "ihy"), "invoke-history"),
    **dict.fromkeys(("net1",), "net"),
}

# Commands that read state and change nothing. ``get-*`` and ``test-*`` are
# read-only by PowerShell convention and are accepted by prefix.
READ_ONLY: frozenset[str] = frozenset(
    {
        "select-object",
        "where-object",
        "sort-object",
        "group-object",
        "measure-object",
        "compare-object",
        "foreach-object",
        "format-table",
        "format-list",
        "format-wide",
        "format-custom",
        "format-hex",
        "out-string",
        "out-host",
        "out-null",
        "out-default",
        "out-gridview",
        "write-output",
        "write-host",
        "write-verbose",
        "write-debug",
        "write-information",
        "write-warning",
        "write-error",
        "select-string",
        "select-xml",
        "convertto-json",
        "convertfrom-json",
        "convertto-csv",
        "convertfrom-csv",
        "convertto-html",
        "convertto-xml",
        "convertfrom-stringdata",
        "convert-path",
        "resolve-path",
        "split-path",
        "join-path",
        "set-location",
        "push-location",
        "pop-location",
        "measure-command",
        "clear-host",
        "start-sleep",
        "new-object",
        "new-timespan",
        "more",
        "tree",
        "whoami",
        "hostname",
        "systeminfo",
        "tasklist",
        "netstat",
        "ping",
        "tracert",
        "pathping",
        "nslookup",
        "findstr",
        "find",
        "ver",
        "vol",
        "help",
        "man",
        "pwd",
        "fc",
        "comp",
        "arp",
        "getmac",
        "driverquery",
        "quser",
        "qprocess",
        "query",
        "where.exe",
        "if",
        "else",
        "elseif",
        "for",
        "while",
        "do",
        "until",
        "switch",
        "try",
        "catch",
        "finally",
        "return",
        "break",
        "continue",
        "param",
        "begin",
        "process",
        "end",
        "exit",
        "throw",
        "function",
        "filter",
        "trap",
    }
)

# (command, first argument) pairs that are read-only.
READ_ONLY_SUBCOMMANDS: dict[str, frozenset[str]] = {
    "git": frozenset(
        {"status", "log", "diff", "show", "rev-parse", "describe", "blame"}
        | {"ls-files", "shortlog", "reflog", "--version"}
    ),
    "winget": frozenset({"list", "search", "show", "--version", "--info"}),
    "pip": frozenset({"list", "show", "freeze", "--version"}),
    "npm": frozenset({"ls", "list", "view", "-v", "--version"}),
    "reg": frozenset({"query"}),
    "sc": frozenset({"query", "queryex", "qc", "qdescription", "qfailure", "sdshow"}),
    "schtasks": frozenset({"/query"}),
    "vssadmin": frozenset({"list"}),
    "route": frozenset({"print"}),
    "auditpol": frozenset({"/get", "/list"}),
    "wevtutil": frozenset({"el", "gl", "qe", "gp", "enum-logs", "get-log"}),
    "klist": frozenset({"tickets", "tgt"}),
    "dism": frozenset({"/get-features", "/get-packages", "/get-driverinfo"}),
}

# Native commands whose switches start with '/' (so "/s" is not a path).
CMD_STYLE = frozenset(
    {
        "del",
        "erase",
        "rd",
        "rmdir",
        "copy",
        "xcopy",
        "robocopy",
        "move",
        "ren",
        "rename",
        "attrib",
        "icacls",
        "takeown",
        "reg",
        "schtasks",
        "sc",
        "net",
        "cipher",
        "format",
        "bcdedit",
        "vssadmin",
        "wmic",
        "taskkill",
        "shutdown",
        "dir",
        "type",
        "certutil",
        "bitsadmin",
        "regsvr32",
        "msiexec",
        "auditpol",
        "wevtutil",
        "ipconfig",
        "fsutil",
    }
)

DELETE_CMDS = frozenset(
    {"remove-item", "clear-content", "clear-item", "remove-itemproperty"}
    | {"clear-itemproperty"}
)
WRITE_CMDS = frozenset(
    {
        "set-content",
        "add-content",
        "out-file",
        "new-item",
        "set-item",
        "set-itemproperty",
        "new-itemproperty",
        "set-acl",
        "tee-object",
        "export-csv",
        "export-clixml",
        "expand-archive",
        "compress-archive",
        "copy-item",
        "move-item",
        "rename-item",
        "attrib",
    }
)
ENUMERATORS = frozenset({"get-childitem", "get-item", "resolve-path"})
DOWNLOADERS = frozenset(
    {"invoke-webrequest", "invoke-restmethod", "start-bitstransfer", "bitsadmin"}
)
DOWNLOAD_METHODS = frozenset(
    {
        "downloadstring",
        "downloaddata",
        "downloadfile",
        "downloadstringtaskasync",
        "downloadfiletaskasync",
        "getstringasync",
        "getasync",
        "getbytearrayasync",
        "openread",
        "uploadstring",
        "uploaddata",
        "uploadfile",
        "uploadvalues",
    }
)
EXEC_METHODS = frozenset({"invokescript", "invoke", "addscript", "invokeasync"})
SAFE_METHODS = frozenset(
    {
        "tostring",
        "split",
        "replace",
        "trim",
        "trimstart",
        "trimend",
        "substring",
        "tolower",
        "toupper",
        "tolowerinvariant",
        "toupperinvariant",
        "contains",
        "startswith",
        "endswith",
        "indexof",
        "lastindexof",
        "padleft",
        "padright",
        "gettype",
        "equals",
        "compareto",
        "getfolderpath",
        "getenvironmentvariable",
        "adddays",
        "addhours",
        "addminutes",
        "addseconds",
        "getfiles",
        "getdirectories",
        "where",
        "foreach",
        "count",
        "join",
        "format",
        "now",
        "round",
        "floor",
        "ceiling",
        "abs",
        "max",
        "min",
        "pow",
        "sqrt",
        "getfilename",
        "getextension",
        "getdirectoryname",
        "combine",
        "getfullpath",
        "exists",
        "tostring",
    }
)
SAFE_STATIC_TYPES = frozenset(
    {
        "math",
        "datetime",
        "timespan",
        "environment",
        "io.path",
        "string",
        "int",
        "int32",
        "int64",
        "double",
        "guid",
        "char",
        "bool",
        "version",
        "regex",
        "text.regularexpressions.regex",
        "globalization.cultureinfo",
    }
)
SAFE_STATIC_MEMBERS = frozenset(
    {"exists", "getfiles", "getdirectories", "readalltext", "readalllines"}
    | {"enumeratefiles", "getlastwritetime"}
)
DESTRUCTIVE_MEMBERS = frozenset(
    {
        "delete",
        "move",
        "moveto",
        "copy",
        "copyto",
        "writealltext",
        "writeallbytes",
        "writealllines",
        "appendalltext",
        "appendalllines",
        "create",
        "createtext",
        "replace",
        "encrypt",
        "setaccesscontrol",
        "setattributes",
        "kill",
        "deletesubkeytree",
        "deletesubkey",
        "deletevalue",
        "setvalue",
    }
)

# Names that are catastrophic in themselves.
L3_NAMES: dict[str, str] = {
    "format-volume": "formats a disk volume",
    "clear-disk": "erases a disk",
    "initialize-disk": "re-initialises a disk",
    "remove-partition": "deletes a disk partition",
    "diskpart": "runs the disk partitioning tool",
    "bootrec": "rewrites boot records",
    "bcdboot": "rewrites boot files",
    "mimikatz": "runs a credential-dumping tool",
    "invoke-mimikatz": "runs a credential-dumping tool",
    "out-minidump": "dumps process memory",
    "invoke-ninjacopy": "copies locked credential files",
    "disable-computerrestore": "disables System Restore",
    "clear-eventlog": "wipes Windows event logs",
    "remove-eventlog": "deletes Windows event logs",
    "new-localuser": "creates a user account",
}

ADMIN_GROUPS = frozenset(
    {
        "administrators",
        "remote desktop users",
        "backup operators",
        "domain admins",
        "enterprise admins",
        "hyper-v administrators",
        "remote management users",
    }
)
SECURITY_SERVICES = frozenset(
    {
        "windefend",
        "mpssvc",
        "wscsvc",
        "sense",
        "wdnissvc",
        "wdfilter",
        "wdboot",
        "securityhealthservice",
        "eventlog",
        "bfe",
        "mpsdrv",
        "sgrmbroker",
    }
)
CRITICAL_PROCESSES = frozenset(
    {
        "lsass",
        "csrss",
        "wininit",
        "winlogon",
        "smss",
        "services",
        "svchost",
        "system",
        "msmpeng",
        "securityhealthservice",
    }
)
SC_SUBCOMMANDS = frozenset(
    {
        "create",
        "config",
        "delete",
        "stop",
        "start",
        "pause",
        "continue",
        "control",
        "failure",
        "sdset",
        "description",
        "triggerinfo",
    }
)
CREDENTIAL_MARKERS = ("mimikatz", "sekurlsa::", "lsadump::", "privilege::debug")
WMI_PERSISTENCE = (
    "__eventfilter",
    "commandlineeventconsumer",
    "activescripteventconsumer",
    "__filtertoconsumerbinding",
)
OBFUSCATION_MARKERS = (
    "frombase64string",
    "[char]",
    "[char[]]",
    "-bxor",
    "-join",
    "::reverse",
    "gzipstream",
    "deflatestream",
    "securestringtoglobalallocunicode",
    "-decode",
)
SCRIPT_EXTS = (".ps1", ".bat", ".cmd", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".hta")
FALSY = frozenset({"$false", "false", "0", "0x0", "0x00000000", "no", "off"})

__all__ = [name for name in dir() if name.isupper()]
