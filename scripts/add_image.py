#!/usr/bin/env python3
"""Adds a picture dropped on the wallpaper picker to the person's images folder.

  add_image.py FOLDER SOURCE
  add_image.py FOLDER - NAME          # the picture as base64 on stdin

SOURCE is a file's path, a file:// URL, or a web address: of a picture, or of a
page that names one (a Pinterest pin). Prints the saved file's path, or why not
(exit status 1).
"""
import base64
import hashlib
import html
import ipaddress
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request

MAX_BYTES = 40 * 1024 * 1024
MAX_PAGE = 5 * 1024 * 1024
TIMEOUT = 20
AGENT = 'Mozilla/5.0 (compatible; kitty-mod)'


class Refused(Exception):
    pass


def kind(data):
    """The extension the bytes call for, else None: a name or a server's word is not trusted."""
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return '.gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    if data.startswith(b'BM'):
        return '.bmp'
    if data.startswith((b'II*\0', b'MM\0*')):
        return '.tiff'
    if data[4:8] == b'ftyp' and data[8:12] in (b'heic', b'heix', b'heif', b'mif1'):
        return '.heic'
    return None


def public(url):
    """Refuses an address that is not the open web: a dropped link must not reach this machine or its network."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise Refused('not a web address')
    try:
        found = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except (OSError, ValueError):
        raise Refused(f'cannot find {parts.hostname}')
    if not all(ipaddress.ip_address(info[4][0].split('%')[0]).is_global for info in found):
        raise Refused(f'{parts.hostname} is not on the public web')


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, url):
        public(url)
        return super().redirect_request(request, fp, code, message, headers, url)


def download(url):
    public(url)
    request = urllib.request.Request(url, headers={'User-Agent': AGENT})
    try:
        with urllib.request.build_opener(Redirects).open(request, timeout=TIMEOUT) as answer:
            data = answer.read(MAX_BYTES + 1)
    except (OSError, ValueError) as error:
        raise Refused(f'could not download: {getattr(error, "reason", error)}')
    if len(data) > MAX_BYTES:
        raise Refused('the file is over 40 MB')
    return data


def page_image(data, url):
    """The picture a page names for sharing (og:image), else None."""
    text = data[:MAX_PAGE].decode('utf-8', 'replace')
    for tag in re.findall(r'<meta\b[^>]*>', text, re.I):
        if re.search(r'(?:property|name)\s*=\s*["\'](?:og:image|twitter:image)(?::src)?["\']', tag, re.I):
            content = re.search(r'content\s*=\s*"([^"]*)"|content\s*=\s*\'([^\']*)\'', tag, re.I)
            if content:
                return urllib.parse.urljoin(url, html.unescape(content.group(1) or content.group(2)))
    return None


def larger(url):
    """Pinterest serves previews under /236x/ and the like: the original first."""
    original = re.sub(r'^(https://i\.pinimg\.com)/\d+x(?:\d+)?/', r'\1/originals/', url)
    return [original, url] if original != url else [url]


def picture(url):
    failed = None
    for address in larger(url):
        try:
            data = download(address)
        except Refused as error:
            failed = error
            continue
        if kind(data):
            return data, address
        named = page_image(data, address)
        if named is None:
            raise Refused('that page or file has no picture')
        for candidate in larger(named):
            try:
                data = download(candidate)
            except Refused as error:
                failed = error
                continue
            if kind(data):
                return data, candidate
        break
    raise failed or Refused('that is not a picture')


def read(source):
    if re.match(r'https?://', source, re.I):
        data, address = picture(source)
        return data, urllib.parse.unquote(urllib.parse.urlsplit(address).path)
    if source.startswith('file://'):
        source = urllib.parse.unquote(urllib.parse.urlsplit(source).path)
    path = os.path.expanduser(source)
    if not os.path.isfile(path):
        raise Refused(f'no such file: {source}')
    if os.path.getsize(path) > MAX_BYTES:
        raise Refused('the file is over 40 MB')
    with open(path, 'rb') as f:
        return f.read(), path


def save(folder, data, name):
    """Keeps the picture under its own name; a different picture of that name gets a hash too."""
    extension = kind(data)
    if extension is None:
        raise Refused('that is not a picture')
    stem = re.sub(r'[^\w.-]+', '-', os.path.splitext(os.path.basename(name))[0]).strip('.-')[:60] or 'picture'
    os.makedirs(folder, exist_ok=True)
    for candidate in (f'{stem}{extension}', f'{stem}-{hashlib.sha256(data).hexdigest()[:8]}{extension}'):
        path = os.path.join(folder, candidate)
        try:
            with open(path, 'xb') as f:
                f.write(data)
            return path
        except FileExistsError:
            with open(path, 'rb') as f:
                if f.read() == data:
                    return path
    raise Refused(f'{candidate} is taken by another picture')


def main(argv):
    attached = len(argv) == 3 and argv[1] == '-'
    if len(argv) != 2 and not attached:
        sys.exit('usage: add_image.py FOLDER SOURCE')
    try:
        if attached:
            data, name = base64.b64decode(sys.stdin.read(MAX_BYTES * 2)), argv[2]
        else:
            data, name = read(argv[1])
        print(save(os.path.expanduser(argv[0]), data, name))
    except (Refused, OSError, ValueError) as error:
        print(error)
        sys.exit(1)


if __name__ == '__main__':
    main(sys.argv[1:])
