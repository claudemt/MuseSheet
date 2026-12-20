"""ShareAgent 通用联网工具（零第三方依赖）：公网抓取、正文提取、搜索与百科。

所有 HTTP 请求只允许公网 http/https，并校验每一跳重定向，避免 SSRF。
项目专属的地理/坐标逻辑应在项目插件中继承 WebTools 扩展。
"""

from __future__ import annotations

import copy
import html
import ipaddress
import json
import re
import socket
import threading
import time
import urllib.parse
from html.parser import HTMLParser
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from typing import Any, Callable

DEFAULT_USER_AGENT = 'ShareAgent-WebTools/1.0 (local assistant)'
WIKI_SITE_RE = re.compile(r'^[a-z0-9-]{2,32}$')
LANG_RE = re.compile(r'^[a-z]{2,3}$')
BLOCKED_HOSTNAMES = {'localhost', 'localhost.localdomain', '0.0.0.0', '::', '::1'}
BLOCKED_SUFFIXES = ('.localhost', '.local', '.internal', '.home.arpa', '.localdomain')


class ToolError(ValueError):
    """工具层可直接展示给 AI / 用户的错误。"""


# ---------------- 安全 URL 校验 ----------------

def _ip_is_public(ip: ipaddress._BaseAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def validate_public_url(url: str, resolver: Callable[..., Any] | None = None) -> str:
    """校验 URL 为公网 http/https 地址；任何私网/回环/元数据地址都拒绝。"""
    text = str(url or '').strip()
    if not text:
        raise ToolError('缺少 URL。')
    parsed = urllib.parse.urlsplit(text)
    if parsed.scheme.lower() not in {'http', 'https'}:
        raise ToolError('只允许访问 http/https 链接。')
    if parsed.username or parsed.password:
        raise ToolError('URL 不能包含用户名或密码。')
    host = (parsed.hostname or '').strip().lower().rstrip('.')
    if not host:
        raise ToolError('URL 缺少主机名。')
    if host in BLOCKED_HOSTNAMES or any(host.endswith(suffix) for suffix in BLOCKED_SUFFIXES):
        raise ToolError(f'不允许访问本机或内网地址：{host}')
    try:
        port = parsed.port or (443 if parsed.scheme.lower() == 'https' else 80)
    except ValueError as exc:
        raise ToolError('URL 端口无效。') from exc
    if not 1 <= port <= 65535:
        raise ToolError('URL 端口无效。')

    literal: ipaddress._BaseAddress | None = None
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not _ip_is_public(literal):
            raise ToolError(f'不允许访问本机或内网地址：{host}')
        return text
    if not re.fullmatch(r'[a-z0-9.-]+', host):
        try:
            host = host.encode('idna').decode('ascii')
        except UnicodeError as exc:
            raise ToolError('主机名无效。') from exc
    lookup = resolver or socket.getaddrinfo
    try:
        infos = lookup(host, port, type=socket.SOCK_STREAM)
    except (OSError, socket.gaierror) as exc:
        raise ToolError(f'无法解析域名：{host}') from exc
    if not infos:
        raise ToolError(f'无法解析域名：{host}')
    for info in infos:
        sockaddr = info[4] if isinstance(info, (tuple, list)) and len(info) >= 5 else None
        address = str(sockaddr[0] if sockaddr else info[0]).split('%', 1)[0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise ToolError(f'域名 {host} 解析结果无效。') from exc
        if not _ip_is_public(ip):
            raise ToolError(f'域名 {host} 指向本机或内网地址，已拒绝访问。')
    return text


# ---------------- HTML / 文本解析 ----------------

_BLOCK_TAGS = {
    'address', 'article', 'aside', 'blockquote', 'br', 'dd', 'div', 'dl', 'dt',
    'figcaption', 'figure', 'footer', 'form', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'header', 'hr', 'li', 'main', 'nav', 'ol', 'p', 'pre', 'section', 'table',
    'tbody', 'thead', 'tr', 'ul',
}
_SKIP_TAGS = {'script', 'style', 'noscript', 'svg', 'template', 'canvas', 'iframe'}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_title = False
        self.title_parts: list[str] = []
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name in _SKIP_TAGS:
            self.skip_depth += 1
            return
        if name == 'title':
            self.in_title = True
            return
        if name in _BLOCK_TAGS and self.skip_depth == 0:
            self.parts.append('\n')

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in _SKIP_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1
            return
        if name == 'title':
            self.in_title = False
            return
        if name in _BLOCK_TAGS and self.skip_depth == 0:
            self.parts.append('\n')

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        if self.in_title:
            self.title_parts.append(data)
        else:
            self.parts.append(data)


def _normalize_text(lines: list[str], max_chars: int) -> str:
    out: list[str] = []
    blank = False
    for raw_line in ''.join(lines).replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        line = re.sub(r'[ \t\f\v]+', ' ', raw_line).strip()
        if not line:
            if out and not blank:
                out.append('')
            blank = True
            continue
        blank = False
        out.append(line)
    text = '\n'.join(out).strip()
    if max_chars and len(text) > max_chars:
        return text[:max_chars].rstrip() + '…'
    return text


def html_to_text(markup: str, max_chars: int = 12000) -> dict[str, Any]:
    parser = _TextExtractor()
    try:
        parser.feed(str(markup or ''))
        parser.close()
    except Exception:
        pass
    title = re.sub(r'\s+', ' ', ''.join(parser.title_parts)).strip()
    text = _normalize_text(parser.parts, max_chars)
    return {'title': title[:300], 'text': text}


def strip_tags(value: str) -> str:
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', str(value or '')))).strip()


def normalize_ddg_url(href: str) -> str:
    raw = html.unescape(str(href or '')).strip()
    if not raw:
        return ''
    if raw.startswith('//'):
        raw = 'https:' + raw
    parsed = urllib.parse.urlsplit(raw)
    host = (parsed.hostname or '').lower()
    if (host == 'duckduckgo.com' or host.endswith('.duckduckgo.com')) and parsed.path.startswith('/l/'):
        targets = urllib.parse.parse_qs(parsed.query).get('uddg')
        if targets:
            return urllib.parse.unquote(targets[0])
    return raw


def _clean_result_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(str(url or '').strip())
    if parsed.scheme.lower() not in {'http', 'https'} or not parsed.netloc:
        return ''
    host = (parsed.hostname or '').lower()
    if host.endswith('duckduckgo.com'):
        return ''
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ''))


class _DuckDuckGoParser(HTMLParser):
    """兼容 html.duckduckgo.com 与 lite.duckduckgo.com 两种结果页。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self.capture_kind = ''
        self.capture_tag = ''
        self.capture_depth = 0
        self.capture_parts: list[str] = []
        self.capture_target: dict[str, str] | None = None

    @staticmethod
    def _classes(attrs: list[tuple[str, str | None]]) -> set[str]:
        for key, value in attrs:
            if key.lower() == 'class' and value:
                return set(value.split())
        return set()

    def _finish_capture(self) -> None:
        if not self.capture_kind:
            return
        text = re.sub(r'\s+', ' ', ''.join(self.capture_parts)).strip()
        if self.capture_kind == 'title' and self.capture_target is not None:
            self.capture_target['title'] = text
        elif self.capture_kind == 'snippet' and self.results:
            if not self.results[-1].get('snippet'):
                self.results[-1]['snippet'] = text
        self.capture_kind = ''
        self.capture_tag = ''
        self.capture_depth = 0
        self.capture_parts = []
        self.capture_target = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        classes = self._classes(attrs)
        if self.capture_kind:
            if name == self.capture_tag:
                self.capture_depth += 1
            return
        if name == 'a' and ('result__a' in classes or 'result-link' in classes):
            href = ''
            for key, value in attrs:
                if key.lower() == 'href':
                    href = value or ''
                    break
            target = {'href': href, 'title': '', 'snippet': ''}
            self.results.append(target)
            self.capture_kind = 'title'
            self.capture_tag = name
            self.capture_depth = 1
            self.capture_parts = []
            self.capture_target = target
            return
        if classes & {'result__snippet', 'result-snippet'}:
            if self.results:
                self.capture_kind = 'snippet'
                self.capture_tag = name
                self.capture_depth = 1
                self.capture_parts = []
                self.capture_target = self.results[-1]

    def handle_endtag(self, tag: str) -> None:
        if not self.capture_kind:
            return
        if tag.lower() == self.capture_tag:
            self.capture_depth -= 1
            if self.capture_depth <= 0:
                self._finish_capture()

    def handle_data(self, data: str) -> None:
        if self.capture_kind:
            self.capture_parts.append(data)


def parse_duckduckgo_html(markup: str, count: int = 8) -> list[dict[str, str]]:
    parser = _DuckDuckGoParser()
    try:
        parser.feed(str(markup or ''))
        parser.close()
    except Exception:
        pass
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in parser.results:
        url = _clean_result_url(normalize_ddg_url(item.get('href') or ''))
        title = re.sub(r'\s+', ' ', item.get('title') or '').strip()
        if not url or not title or url in seen:
            continue
        seen.add(url)
        results.append({
            'title': title[:200],
            'url': url,
            'snippet': (item.get('snippet') or '')[:600],
            'source': 'duckduckgo',
        })
        if len(results) >= count:
            break
    return results


class WebTools:
    def __init__(self, *, timeout: float = 15.0, max_fetch_bytes: int = 2_500_000,
                 user_agent: str = DEFAULT_USER_AGENT, resolver: Callable[..., Any] | None = None,
                 searx_url: str = '', nominatim_interval: float = 1.0,
                 coordinate_transform: Callable[[float, float], tuple[float, float]] | None = None):
        self.timeout = max(1.0, float(timeout))
        self.max_fetch_bytes = max(16_000, int(max_fetch_bytes))
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.resolver = resolver
        self.searx_url = str(searx_url or '').strip().rstrip('/')
        self.nominatim_interval = max(0.0, float(nominatim_interval))
        self.coordinate_transform = coordinate_transform
        self._lock = threading.RLock()
        self._cache: dict[str, tuple[float, Any]] = {}
        self._last_request: dict[str, float] = {}

    # ---- 基础 HTTP ----
    def _cache_get(self, key: str) -> Any | None:
        with self._lock:
            item = self._cache.get(key)
            if not item:
                return None
            expires_at, value = item
            if expires_at <= time.monotonic():
                self._cache.pop(key, None)
                return None
            return copy.deepcopy(value)

    def _cache_set(self, key: str, value: Any, ttl: float = 600.0) -> Any:
        with self._lock:
            if len(self._cache) >= 256:
                now = time.monotonic()
                for stale_key in [k for k, (exp, _v) in self._cache.items() if exp <= now]:
                    self._cache.pop(stale_key, None)
                while len(self._cache) >= 256:
                    self._cache.pop(next(iter(self._cache)))
            self._cache[key] = (time.monotonic() + max(1.0, ttl), copy.deepcopy(value))
        return value

    def _throttle(self, key: str, min_interval: float) -> None:
        if min_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            wait = (self._last_request.get(key, 0.0) + min_interval) - now
            if wait > 0:
                time.sleep(min(wait, min_interval))
            self._last_request[key] = time.monotonic()

    def _validate_url(self, url: str) -> str:
        return validate_public_url(url, resolver=self.resolver)

    def _request(self, url: str, headers: dict[str, str], timeout: float, max_bytes: int) -> tuple[int, dict[str, str], bytes, str]:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or '').encode('idna').decode('ascii')
        port = parsed.port or (443 if parsed.scheme.lower() == 'https' else 80)
        target = parsed.path or '/'
        if parsed.query:
            target += '?' + parsed.query
        connection_cls = HTTPSConnection if parsed.scheme.lower() == 'https' else HTTPConnection
        connection = connection_cls(host, port, timeout=timeout)
        try:
            connection.request('GET', target, headers=headers)
            response = connection.getresponse()
            status = int(response.status)
            response_headers: dict[str, str] = {}
            for key, value in response.getheaders():
                response_headers[str(key).lower()] = str(value)
            body = response.read(max_bytes + 1)
            return status, response_headers, body[:max_bytes], url
        except (OSError, HTTPException) as exc:
            raise ToolError(f'网络请求失败：{type(exc).__name__}: {exc}') from exc
        finally:
            try:
                connection.close()
            except Exception:
                pass

    def fetch_response(self, url: str, *, headers: dict[str, str] | None = None,
                       timeout: float | None = None, max_bytes: int | None = None) -> dict[str, Any]:
        current = str(url or '').strip()
        request_headers = {
            'User-Agent': self.user_agent,
            'Accept': 'text/html,application/json;q=0.9,text/plain;q=0.8,*/*;q=0.5',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.6',
            'Connection': 'close',
        }
        if headers:
            request_headers.update({str(k): str(v) for k, v in headers.items()})
        for _hop in range(4):
            validated = self._validate_url(current)
            status, response_headers, body, final_url = self._request(
                validated, request_headers, float(timeout or self.timeout), int(max_bytes or self.max_fetch_bytes),
            )
            if status in {301, 302, 303, 307, 308}:
                location = response_headers.get('location', '').strip()
                if not location:
                    raise ToolError(f'重定向缺少 Location：{current[:120]}')
                current = urllib.parse.urljoin(validated, location)
                continue
            if status < 200 or status >= 300:
                raise ToolError(f'请求失败（HTTP {status}）：{urllib.parse.urlsplit(validated).netloc}')
            return {
                'url': final_url,
                'status': status,
                'headers': response_headers,
                'body': body,
            }
        raise ToolError('重定向次数过多。')

    @staticmethod
    def _decode_body(body: bytes, content_type: str) -> str:
        charset = 'utf-8'
        match = re.search(r'charset\s*=\s*["\']?([\w.-]+)', content_type or '', re.I)
        if match:
            charset = match.group(1)
        try:
            return body.decode(charset, 'replace')
        except LookupError:
            return body.decode('utf-8', 'replace')

    def fetch_text(self, url: str, *, headers: dict[str, str] | None = None,
                   timeout: float | None = None, max_bytes: int | None = None) -> str:
        response = self.fetch_response(url, headers=headers, timeout=timeout, max_bytes=max_bytes)
        content_type = response['headers'].get('content-type', '')
        return self._decode_body(response['body'], content_type)

    def fetch_json(self, url: str, *, headers: dict[str, str] | None = None,
                   timeout: float | None = None) -> Any:
        response = self.fetch_response(url, headers=headers, timeout=timeout)
        content_type = response['headers'].get('content-type', '')
        text = self._decode_body(response['body'], content_type)
        try:
            return json.loads(text)
        except ValueError as exc:
            raise ToolError(f'接口返回了无效 JSON：{urllib.parse.urlsplit(url).netloc}') from exc

    # ---- 维基百科 / 维基导游 ----
    def _wiki_search(self, domain: str, query: str, limit: int = 5) -> list[dict[str, Any]]:
        if not WIKI_SITE_RE.fullmatch(domain):
            raise ToolError('维基站点无效。')
        params = urllib.parse.urlencode({
            'action': 'query',
            'list': 'search',
            'srsearch': query,
            'srlimit': max(1, min(int(limit), 10)),
            'format': 'json',
            'utf8': '1',
        })
        url = f'https://{domain}/w/api.php?{params}'
        data = self.fetch_json(url, headers={'Accept': 'application/json'})
        rows = ((data.get('query') or {}).get('search') or []) if isinstance(data, dict) else []
        results: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = str(row.get('title') or '').strip()
            if not title:
                continue
            results.append({
                'title': title,
                'snippet': strip_tags(str(row.get('snippet') or ''))[:500],
                'url': f'https://{domain}/wiki/{urllib.parse.quote(title.replace(" ", "_"))}',
                'source': domain,
                'lang': domain.split('.', 1)[0],
                'pageid': row.get('pageid'),
            })
        return results

    def _wiki_page(self, domain: str, title: str, max_chars: int = 1200) -> dict[str, Any] | None:
        if not WIKI_SITE_RE.fullmatch(domain):
            raise ToolError('维基站点无效。')
        params = urllib.parse.urlencode({
            'action': 'query',
            'prop': 'extracts|pageimages|coordinates|info',
            'inprop': 'url',
            'exintro': '1',
            'explaintext': '1',
            'redirects': '1',
            'titles': title,
            'format': 'json',
            'utf8': '1',
            'piprop': 'thumbnail',
            'pithumbsize': '480',
        })
        url = f'https://{domain}/w/api.php?{params}'
        data = self.fetch_json(url, headers={'Accept': 'application/json'})
        pages = ((data.get('query') or {}).get('pages') or {}) if isinstance(data, dict) else {}
        if isinstance(pages, dict):
            entries = list(pages.values())
        elif isinstance(pages, list):
            entries = pages
        else:
            entries = []
        for page in entries:
            if not isinstance(page, dict) or page.get('missing') is not None:
                continue
            extract = str(page.get('extract') or '').strip()
            page_title = str(page.get('title') or title).strip()
            if not extract and not page_title:
                continue
            if len(extract) > max_chars:
                extract = extract[:max_chars].rstrip() + '…'
            thumbnail = ''
            if isinstance(page.get('thumbnail'), dict):
                thumbnail = str(page['thumbnail'].get('source') or '')
            info: dict[str, Any] = {
                'title': page_title,
                'extract': extract,
                'url': str(page.get('fullurl') or f'https://{domain}/wiki/{urllib.parse.quote(page_title.replace(" ", "_"))}'),
                'thumbnail': thumbnail,
                'source': domain,
                'lang': domain.split('.', 1)[0],
            }
            coords = page.get('coordinates')
            if isinstance(coords, list) and coords and isinstance(coords[0], dict):
                try:
                    w_lng = float(coords[0].get('lon'))
                    w_lat = float(coords[0].get('lat'))
                    if self.coordinate_transform is not None:
                        g_lng, g_lat = self.coordinate_transform(w_lng, w_lat)
                        info['lng'] = round(g_lng, 6)
                        info['lat'] = round(g_lat, 6)
                        info['wgs84'] = {'lng': round(w_lng, 6), 'lat': round(w_lat, 6)}
                    else:
                        info['lng'] = round(w_lng, 6)
                        info['lat'] = round(w_lat, 6)
                except (TypeError, ValueError):
                    pass
            return info
        return None

    # ---- 网页搜索 ----
    def _searx_search(self, query: str, count: int) -> list[dict[str, str]]:
        if not self.searx_url:
            return []
        params = urllib.parse.urlencode({'q': query, 'format': 'json', 'language': 'zh-CN'})
        url = f'{self.searx_url}/search?{params}'
        data = self.fetch_json(url, headers={'Accept': 'application/json'})
        rows = data.get('results') if isinstance(data, dict) else None
        results: list[dict[str, str]] = []
        for row in (rows or [])[:count]:
            if not isinstance(row, dict):
                continue
            link = _clean_result_url(str(row.get('url') or ''))
            title = str(row.get('title') or '').strip()
            if not link or not title:
                continue
            results.append({
                'title': title[:200],
                'url': link,
                'snippet': str(row.get('content') or '')[:600],
                'source': 'searxng',
            })
        return results

    def _duckduckgo_search(self, query: str, count: int, notes: list[str]) -> list[dict[str, str]]:
        results: list[dict[str, str]] = []
        encoded = urllib.parse.quote_plus(query)
        sources = [
            ('duckduckgo', f'https://html.duckduckgo.com/html/?q={encoded}'),
            ('duckduckgo-lite', f'https://lite.duckduckgo.com/lite/?q={encoded}'),
        ]
        for label, url in sources:
            if len(results) >= max(3, count):
                break
            try:
                markup = self.fetch_text(url, headers={'Accept': 'text/html,application/xhtml+xml'})
                parsed = parse_duckduckgo_html(markup, count)
                for item in parsed:
                    if label != 'duckduckgo':
                        item['source'] = label
                    if all(item['url'] != existing['url'] for existing in results):
                        results.append(item)
            except Exception as exc:
                notes.append(f'{label}: {exc}')
        if len(results) < 2:
            try:
                params = urllib.parse.urlencode({
                    'q': query, 'format': 'json', 'no_html': '1', 'skip_disambig': '1',
                })
                data = self.fetch_json(f'https://api.duckduckgo.com/?{params}', headers={'Accept': 'application/json'})
                if isinstance(data, dict):
                    abstract = str(data.get('AbstractText') or '').strip()
                    abstract_url = _clean_result_url(str(data.get('AbstractURL') or ''))
                    if abstract and abstract_url and all(abstract_url != item['url'] for item in results):
                        results.append({
                            'title': str(data.get('Heading') or query)[:200],
                            'url': abstract_url,
                            'snippet': abstract[:600],
                            'source': 'duckduckgo-instant',
                        })
                    topics = list(data.get('RelatedTopics') or [])
                    for topic in topics:
                        if len(results) >= count:
                            break
                        if not isinstance(topic, dict) or not topic.get('FirstURL'):
                            continue
                        link = _clean_result_url(str(topic.get('FirstURL') or ''))
                        text = str(topic.get('Text') or '').strip()
                        if not link or not text or any(link == item['url'] for item in results):
                            continue
                        results.append({
                            'title': text.split(' - ', 1)[0][:200],
                            'url': link,
                            'snippet': text[:600],
                            'source': 'duckduckgo-instant',
                        })
            except Exception as exc:
                notes.append(f'duckduckgo-instant: {exc}')
        return results

    def _wiki_fallback_search(self, query: str, count: int, notes: list[str]) -> list[dict[str, str]]:
        results: list[dict[str, str]] = []
        for domain in ('zh.wikipedia.org', 'en.wikipedia.org', 'zh.wikivoyage.org'):
            if len(results) >= count:
                break
            try:
                for item in self._wiki_search(domain, query, max(2, count - len(results))):
                    if any(item['url'] == existing['url'] for existing in results):
                        continue
                    results.append({
                        'title': item['title'],
                        'url': item['url'],
                        'snippet': item['snippet'],
                        'source': item['source'],
                    })
            except Exception as exc:
                notes.append(f'{domain}: {exc}')
        return results

    def web_search(self, query: str, count: int = 6) -> dict[str, Any]:
        text = re.sub(r'\s+', ' ', str(query or '')).strip()
        if not text:
            raise ToolError('搜索关键词不能为空。')
        if len(text) > 200:
            text = text[:200]
        limit = max(1, min(int(count or 6), 10))
        cache_key = f'web_search:{text}:{limit}'
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        notes: list[str] = []
        results: list[dict[str, str]] = []
        if self.searx_url:
            try:
                results.extend(self._searx_search(text, limit))
            except Exception as exc:
                notes.append(f'searxng: {exc}')
        if len(results) < max(3, limit // 2):
            for item in self._duckduckgo_search(text, limit, notes):
                if len(results) >= limit:
                    break
                if all(item['url'] != existing['url'] for existing in results):
                    results.append(item)
        if len(results) < 3:
            for item in self._wiki_fallback_search(text, limit - len(results), notes):
                if len(results) >= limit:
                    break
                if all(item['url'] != existing['url'] for existing in results):
                    results.append(item)
        results = results[:limit]
        if not results:
            raise ToolError('联网搜索无结果，换关键词重试。')
        payload = {'query': text, 'results': results}
        if notes and len(results) < limit:
            payload['notes'] = notes[:4]
        return self._cache_set(cache_key, payload, 600.0)

    # ---- 网页抓取 ----
    def web_fetch(self, url: str, max_chars: int = 8000) -> dict[str, Any]:
        target = str(url or '').strip()
        limit = max(500, min(int(max_chars or 8000), 30000))
        response = self.fetch_response(target)
        content_type = response['headers'].get('content-type', '')
        raw_text = self._decode_body(response['body'], content_type)
        if 'json' in content_type.lower() or raw_text.lstrip().startswith(('{', '[')):
            text = raw_text.strip()
            title = ''
            if len(text) > limit:
                text = text[:limit].rstrip() + '…'
        elif 'html' in content_type.lower() or re.search(r'<html|<body|<div|<p\b', raw_text[:2000], re.I):
            parsed = html_to_text(raw_text, max_chars=limit)
            title = parsed['title']
            text = parsed['text']
        else:
            title = ''
            text = raw_text.strip()
            if len(text) > limit:
                text = text[:limit].rstrip() + '…'
        if not text:
            raise ToolError('页面没有可读文本内容。')
        return {
            'url': response['url'],
            'title': title or '',
            'content_type': content_type,
            'text': text,
            'truncated': len(text) >= limit,
        }
