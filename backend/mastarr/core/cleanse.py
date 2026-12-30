"""Log message cleanser.

Ported from Radarr: src/NzbDrone.Common/Instrumentation/CleanseLogMessage.cs
The rule list and order are copied verbatim (C# verbatim-string `""` became `"`).
Mastarr-specific rules (Plex JSON tokens, auth headers) are appended at the end.
"""

from __future__ import annotations

import ipaddress

import regex

_I = regex.IGNORECASE

_CLEANSING_RULES: list[regex.Pattern[str]] = [
    # Url
    regex.compile(r'(?<=\?|&|: )(apikey|(?:access[-_]?)?token|passkey|auth|authkey|user|uid|api|[a-z_]*apikey|account|passwd)=(?<secret>[^&=]+?)(?=[ "&=]|$)', _I),
    regex.compile(r"(?<=\?|&)[^=]*?(username|password)=(?<secret>[^&=]+?)(?= |&|$)", _I),
    regex.compile(r"rss(24h)?\.torrentleech\.org/(?!rss)(?<secret>[0-9a-z]+)", _I),
    regex.compile(r"torrentleech\.org/rss/download/[0-9]+/(?<secret>[0-9a-z]+)", _I),
    regex.compile(r"iptorrents\.com/[/a-z0-9?&;]*?(?:[?&;](u|tp)=(?<secret>[^&=;]+?))+(?= |;|&|$)", _I),
    regex.compile(r"/fetch/[a-z0-9]{32}/(?<secret>[a-z0-9]{32})"),
    regex.compile(r"getnzb.*?(?<=\?|&)(r)=(?<secret>[^&=]+?)(?= |&|$)", _I),
    regex.compile(r"\b(\w*)?(_?(?<!use|get_)token|username|passwo?rd)=(?<secret>[^&=]+?)(?= |&|$|;)", _I),
    regex.compile(r"-hd.me/torrent/[a-z0-9-]\.[0-9]+\.(?<secret>[0-9a-z]+)", _I),
    # Trackers Announce Keys; Designed for Qbit Json; should work for all in theory
    regex.compile(r"announce(\.php)?(/|%2f|%3fpasskey%3d)(?<secret>[a-z0-9]{16,})|(?<secret>[a-z0-9]{16,})(/|%2f)announce", _I),
    # Path
    regex.compile(r'C:\\Users\\(?<secret>[^"]+?)(\\|$)', _I),
    regex.compile(r'/(home|Users)/(?<secret>[^/"]+?)(/|$)', _I),
    # Email
    regex.compile(r"\b(?<secret>[a-z0-9._%+-]+)@[a-z0-9.-]+\.[a-z]{2,}\b", _I),
    # NzbGet
    regex.compile(r'"Name"\s*:\s*"[^"]*(username|password)"\s*,\s*"Value"\s*:\s*"(?<secret>[^"]+?)"', _I),
    # Sabnzbd
    regex.compile(r'"[^"]*(username|password|api_?key|nzb_key)"\s*:\s*"(?<secret>[^"]+?)"', _I),
    regex.compile(r'"email_(account|to|from|pwd)"\s*:\s*"(?<secret>[^"]+?)"', _I),
    # uTorrent
    regex.compile(r'\["[a-z._]*(username|password)",\d,"(?<secret>[^"]+?)"', _I),
    regex.compile(r'\["(boss_key|boss_key_salt|proxy\.proxy)",\d,"(?<secret>[^"]+?)"', _I),
    # Deluge
    regex.compile(r'auth.login\("(?<secret>[^"]+?)"', _I),
    # BroadcastheNet
    regex.compile(r'"?method"?\s*:\s*"(getTorrents)",\s*"?params"?\s*:\s*\[\s*"(?<secret>[^"]+?)"', _I),
    regex.compile(r'getTorrents\("(?<secret>[^"]+?)"', _I),
    regex.compile(r'(?<=\?|&)(authkey|torrent_pass)=(?<secret>[^&=]+?)(?="|&|$)', _I),
    # Plex
    regex.compile(r"(?<=\?|&)(X-Plex-Client-Identifier|X-Plex-Token)=(?<secret>[^&=]+?)(?= |&|$)", _I),
    # Notifiarr
    regex.compile(r"api/v[0-9]/notification/radarr/(?<secret>[\w-]+)", _I),
    # Discord
    regex.compile(r"discord.com/api/webhooks/((?<secret>[\w-]+)/)?(?<secret>[\w-]+)", _I),
    # Telegram
    regex.compile(r"api.telegram.org/bot(?<id>[\d]+):(?<secret>[\w-]+)/", _I),
    # --- Mastarr additions (not in Radarr) ---
    # Plex JSON payloads and headers, our own API keys, bearer tokens.
    regex.compile(r'"(authToken|accessToken|auth_token|plexToken|token)"\s*:\s*"(?<secret>[^"]+?)"', _I),
    regex.compile(r"(X-Plex-Token|X-Api-Key|X-API-Key)[\"']?\s*[:=]\s*[\"']?(?<secret>[\w-]{6,})", _I),
    regex.compile(r"\b(Bearer|Basic)\s+(?<secret>[A-Za-z0-9._~+/=-]{8,})"),
]

_CLEANSE_REMOTE_IP = regex.compile(r"(?:Auth-\w+(?<!Failure|Unauthorized) ip|from) (\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})")

REMOVED = "(removed)"


def _replace_secrets(match: regex.Match[str]) -> str:
    value = match.group(0)
    base = match.start()
    # Replace captures from last to first so earlier offsets stay valid (same as the C# Reverse()).
    spans = sorted(match.spans("secret"), reverse=True)
    for start, end in spans:
        if start < 0:
            continue
        value = value[: start - base] + REMOVED + value[end - base :]
    return value


def _is_local_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return True  # not a parseable IP: leave it alone, like IPAddress.TryParse failing
    return address.is_private or address.is_loopback or address.is_link_local


def _cleanse_remote_ip(match: regex.Match[str]) -> str:
    value_ip = match.group(1)
    if _is_local_address(value_ip):
        return match.group(0)
    prefix = match.group(0)[: match.start(1) - match.start()]
    postfix = match.group(0)[match.end(1) - match.start() :]
    items = value_ip.split(".")
    return f"{prefix}{items[0]}.*.*.{items[3]}{postfix}"


def cleanse(message: str) -> str:
    if not message or message.isspace():
        return message
    for rule in _CLEANSING_RULES:
        message = rule.sub(_replace_secrets, message)
    return _CLEANSE_REMOTE_IP.sub(_cleanse_remote_ip, message)
