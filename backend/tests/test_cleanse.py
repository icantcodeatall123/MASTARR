"""Ported from Radarr: src/NzbDrone.Common.Test/InstrumentationTests/CleanseLogMessageFixture.cs (all cases)."""

from __future__ import annotations

import pytest

from mastarr.core.cleanse import cleanse

SHOULD_CLEAN = [
    # Indexer Urls
    r"https://iptorrents.com/torrents/rss?u=mySecret;tp=mySecret;l5;download",
    r"http://rss.torrentleech.org/mySecret",
    r"https://rss24h.torrentleech.org/mySecret",
    r"http://rss.torrentleech.org/rss/download/12345/01233210/file.name-RLSGRP.torrent",
    r"https://www.torrentleech.org/rss/download/12345/01233210/file.name-RLSGRP.torrent",
    r"http://www.bitmetv.org/rss.php?uid=mySecret&passkey=mySecret",
    r"https://rss.omgwtfnzbs.org/rss-search.php?catid=19,20&user=sonarr&api=mySecret&eng=1",
    r"https://dognzb.cr/fetch/2b51db35e1912ffc138825a12b9933d2/2b51db35e1910123321025a12b9933d2",
    r"https://baconbits.org/feeds.php?feed=torrents_tv&user=12345&auth=2b51db35e1910123321025a12b9933d2&passkey=mySecret&authkey=2b51db35e1910123321025a12b9933d2",
    r"http://127.0.0.1:9117/dl/indexername?jackett_apikey=flwjiefewklfjacketmySecretsdfldskjfsdlk&path=we0re9f0sdfbase64sfdkfjsdlfjk&file=The+Torrent+File+Name.torrent",
    r"http://nzb.su/getnzb/2b51db35e1912ffc138825a12b9933d2.nzb&i=37292&r=2b51db35e1910123321025a12b9933d2",
    r"https://b-hd.me/torrent/download/auto.343756.is1t1pl127p1sfwur8h4kgyhg1wcsn05",
    r"https://b-hd.me/torrent/download/a-slug-in-the-url.343756.is1t1pl127p1sfwur8h4kgyhg1wcsn05",
    # NzbGet
    r'{ "Name" : "ControlUsername", "Value" : "mySecret" }, { "Name" : "ControlPassword", "Value" : "mySecret" }, ',
    r'{ "Name" : "Server1.Username", "Value" : "mySecret" }, { "Name" : "Server1.Password", "Value" : "mySecret" }, ',
    # Sabnzbd
    r"http://127.0.0.1:1234/api/call?vv=1&apikey=mySecret",
    r"http://127.0.0.1:1234/api/call?vv=1&ma_username=mySecret&ma_password=mySecret",
    r'"config":{"newzbin":{"username":"mySecret","password":"mySecret"}',
    r'"nzbxxx":{"username":"mySecret","apikey":"mySecret"}',
    r'"growl":{"growl_password":"mySecret","growl_server":""}',
    r'"nzbmatrix":{"username":"mySecret","apikey":"mySecret"}',
    r'"misc":{"username":"mySecret","api_key":"mySecret","password":"mySecret","nzb_key":"mySecret"}',
    r'"servers":[{"username":"mySecret","password":"mySecret"}]',
    r'"misc":{"email_account":"mySecret","email_to":[],"email_from":"","email_pwd":"mySecret"}',
    # uTorrent
    r"http://localhost:9091/gui/?token=wThmph5l0ZXfH-a6WOA4lqiLvyjCP0FpMrMeXmySecret_VXBO11HoKL751MAAAAA&list=1",
    r',["boss_key",0,"mySecret",{"access":"Y"}],["boss_key_salt",0,"mySecret",{"access":"W"}]',
    r',["webui.username",2,"mySecret",{"access":"Y"}],["webui.password",2,"mySecret",{"access":"Y"}]',
    r',["webui.uconnect_username",2,"mySecret",{"access":"Y"}],["webui.uconnect_password",2,"mySecret",{"access":"Y"}]',
    r',["proxy.proxy",2,"mySecret",{"access":"Y"}]',
    r',["proxy.username",2,"mySecret",{"access":"Y"}],["proxy.password",2,"mySecret",{"access":"Y"}]',
    # Deluge
    r',{"download_location": "C:\Users\\mySecret mySecret\\Downloads"}',
    r',{"download_location": "/home/mySecret/Downloads"}',
    r',{"download_location": "/Users/mySecret/Downloads"}',
    r'auth.login("mySecret")',
    # Download Station
    r"webapi/entry.cgi?api=(removed)&version=2&method=login&account=01233210&passwd=mySecret&format=sid&session=DownloadStation",
    # BroadcastheNet
    r'method: "getTorrents", "params": [ "mySecret",',
    r'getTorrents("mySecret", [asdfasdf], 100, 0)',
    r'"DownloadURL":"https:\/\/broadcasthe.net\/torrents.php?action=download&id=123&authkey=mySecret&torrent_pass=mySecret"',
    # Plex
    r" http://localhost:32400/library/metadata/12345/refresh?X-Plex-Client-Identifier=1234530f-422f-4aac-b6b3-01233210aaaa&X-Plex-Product=Sonarr&X-Plex-Platform=Windows&X-Plex-Platform-Version=7&X-Plex-Device-Name=Sonarr&X-Plex-Version=3.0.3.833&X-Plex-Token=mySecret",
    # Internal
    r"OutputPath=/home/mySecret/Downloads",
    r"OutputPath=/Users/mySecret/Downloads",
    "Hardlinking episode file: /home/mySecret/Downloads to /media/abc.mkv",
    "Hardlinking episode file: /Users/mySecret/Downloads to /media/abc.mkv",
    "Hardlink '/home/mySecret/Downloads/abs.mkv' to '/media/abc.mkv' failed.",
    "Hardlink '/Users/mySecret/Downloads/abs.mkv' to '/media/abc.mkv' failed.",
    "https://notifiarr.com/notifier.php: api=1234530f-422f-4aac-b6b3-01233210aaaa&radarr_health_issue_message=Download",
    "/readarr/signalr/messages/negotiate?access_token=1234530f422f4aacb6b301233210aaaa&negotiateVersion=1",
    r"[Info] MigrationController: *** Migrating Database=radarr-main;Host=postgres14;Username=mySecret;Password=mySecret;Port=5432;Enlist=False ***",
    r"[Info] MigrationController: *** Migrating Database=radarr-main;Host=postgres14;Username=mySecret;Password=mySecret;Port=5432;token=mySecret;Enlist=False&username=mySecret;mypassword=mySecret;mypass=shouldkeep1;test_token=mySecret;password=123%@%_@!#^#@;use_password=mySecret;get_token=shouldkeep2;usetoken=shouldkeep3;passwrd=mySecret;",
    # Announce URLs (passkeys) Magnet & Tracker
    r'magnet_uri":"magnet:?xt=urn:btih:9pr04sgkillroyimaveql2tyu8xyui&dn=&tr=https%3a%2f%2fxxx.yyy%2f9pr04sg601233210IMAveQL2tyu8xyui%2fannounce"}',
    r'magnet_uri":"magnet:?xt=urn:btih:9pr04sgkillroyimaveql2tyu8xyui&dn=&tr=https%3a%2f%2fxxx.yyy%2ftracker.php%2f9pr04sg601233210IMAveQL2tyu8xyui%2fannounce"}',
    r'magnet_uri":"magnet:?xt=urn:btih:9pr04sgkillroyimaveql2tyu8xyui&dn=&tr=https%3a%2f%2fxxx.yyy%2fannounce%2f9pr04sg601233210IMAveQL2tyu8xyui"}',
    r'magnet_uri":"magnet:?xt=urn:btih:9pr04sgkillroyimaveql2tyu8xyui&dn=&tr=https%3a%2f%2fxxx.yyy%2fannounce.php%3fpasskey%3d9pr04sg601233210IMAveQL2tyu8xyui"}',
    r'tracker":"https://xxx.yyy/9pr04sg601233210IMAveQL2tyu8xyui/announce"}',
    r'tracker":"https://xxx.yyy/tracker.php/9pr04sg601233210IMAveQL2tyu8xyui/announce"}',
    r'tracker":"https://xxx.yyy/announce/9pr04sg601233210IMAveQL2tyu8xyui"}',
    r'tracker":"https://xxx.yyy/announce.php?passkey=9pr04sg601233210IMAveQL2tyu8xyui"}',
    r'tracker":"http://xxx.yyy/announce.php?passkey=9pr04sg601233210IMAveQL2tyu8xyui","info":"http://xxx.yyy/info?a=b"',
    # Notifiarr
    r"https://xxx.yyy/api/v1/notification/radarr/9pr04sg6-0123-3210-imav-eql2tyu8xyui",
    # Discord
    r"https://discord.com/api/webhooks/mySecret",
    r"https://discord.com/api/webhooks/mySecret/01233210",
    # Telegram
    r"https://api.telegram.org/bot1234567890:mySecret/sendmessage: chat_id=123456&parse_mode=HTML&text=<text>",
    r"https://api.telegram.org/bot1234567890:mySecret/",
]


@pytest.mark.parametrize("message", SHOULD_CLEAN)
def test_should_clean_message(message: str) -> None:
    cleansed = cleanse(message)
    assert "mySecret" not in cleansed
    assert "123%@%_@!#^#@" not in cleansed
    assert "01233210" not in cleansed


@pytest.mark.parametrize(
    "message",
    [
        r"[Info] MigrationController: *** Migrating Database=radarr-main;Host=postgres14;Username=mySecret;Password=mySecret;Port=5432;token=mySecret;Enlist=False&username=mySecret;mypassword=mySecret;mypass=shouldkeep1;test_token=mySecret;password=123%@%_@!#^#@;use_password=mySecret;get_token=shouldkeep2;usetoken=shouldkeep3;passwrd=mySecret;",
    ],
)
def test_should_keep_message(message: str) -> None:
    cleansed = cleanse(message)
    assert "mySecret" not in cleansed
    assert "123%@%_@!#^#@" not in cleansed
    assert "01233210" not in cleansed
    assert "shouldkeep1" in cleansed
    assert "shouldkeep2" in cleansed
    assert "shouldkeep3" in cleansed


@pytest.mark.parametrize(
    "message",
    [
        r"Some message (from 32.2.3.5 user agent)",
        r"Auth-Invalidated ip 32.2.3.5",
        r"Auth-Success ip 32.2.3.5",
        r"Auth-Logout ip 32.2.3.5",
    ],
)
def test_should_clean_ipaddress(message: str) -> None:
    assert ".2.3." not in cleanse(message)


@pytest.mark.parametrize(
    "message",
    [
        r"User 'mySecret@example.com' is not authorized to access this application",
        r"Auth-Logout ip 127.0.0.1 username 'mySecret@example.com'",
        r"Sending email to mySecret@sub.example.co.uk failed",
    ],
)
def test_should_clean_email(message: str) -> None:
    cleansed = cleanse(message)
    assert "mySecret" not in cleansed
    assert "(removed)@" in cleansed


@pytest.mark.parametrize(
    "message",
    [
        r"Some message (from 10.2.3.2 user agent)",
        r"Auth-Unauthorized ip 32.2.3.5",
        r"Auth-Failure ip 32.2.3.5",
    ],
)
def test_should_not_clean_ipaddress(message: str) -> None:
    assert cleanse(message) == message


# --- Mastarr additions ---------------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        '{"authToken":"mySecret","id":1}',
        "headers={'X-Plex-Token': 'mySecretToken123'}",
        "X-Api-Key: mySecretKey12345",
        "Authorization: Bearer mySecretBearerToken",
    ],
)
def test_mastarr_rules(message: str) -> None:
    assert "mySecret" not in cleanse(message)
