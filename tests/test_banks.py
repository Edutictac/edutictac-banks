import gzip

import httpx
import pytest

from edutictac_banks import Banks, BankError, sanitize_svg, testing
from edutictac_banks.banks import english_terms

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
JPEG = b"\xff\xd8\xff" + b"0" * 40
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M3 3h18v18H3z" stroke="#1f2937"/></svg>'


def j(data):
    return httpx.Response(200, json=data)


@pytest.fixture
def net(monkeypatch):
    routes, calls = {}, []

    def handler(request: httpx.Request):
        calls.append(str(request.url))
        for prefix, reply in routes.items():
            if str(request.url).startswith(prefix):
                return reply(request) if callable(reply) else reply
        return httpx.Response(404)

    testing.install(monkeypatch, handler)
    return routes, calls


def test_prefixes_and_native_ids(net):
    routes, _ = net
    routes["https://api.arasaac.org/api/pictograms/ca/search/sol"] = j([{"_id": 7, "keywords": [{"keyword": "sol"}]}])
    items = Banks(image_prefix="/api/image-banks").search("arasaac", "sol", "va")["items"]
    assert items[0]["id"] == 7 and items[0]["thumbnail_url"] == "/api/image-banks/arasaac/7/thumbnail"
    items = Banks().search("arasaac", "sol", "va")["items"]
    assert items[0]["content_url"] == "/api/assets/v1/banks/arasaac/7/content"


def test_arasaac_topics_tell_the_senses_of_a_word_apart(net):
    routes, _ = net
    routes["https://api.arasaac.org/api/pictograms/es/search/rat"] = j([
        {"_id": 1, "keywords": [{"keyword": "ratón"}], "categories": ["hardware"], "tags": ["computing", "hardware", 5, ""]},
        {"_id": 2, "keywords": [], "categories": "mammal", "tags": None}])
    items = Banks().search("arasaac", "rat", "es")["items"]
    assert [item["topics"] for item in items] == [["hardware", "computing"], []]


def test_image_signature_and_size(net):
    routes, _ = net
    banks = Banks()
    routes["https://static.arasaac.org/pictograms/5/5_300.png"] = httpx.Response(200, content=PNG)
    assert banks.image("arasaac", "5", 300) == (PNG, "image/png")
    routes["https://static.arasaac.org/pictograms/6/6_300.png"] = httpx.Response(200, content=b"<html>x</html>")
    with pytest.raises(BankError) as error:
        banks.image("arasaac", "6", 300)
    assert (error.value.status, error.value.code) == (502, "bank_invalid_image")
    routes["https://static.arasaac.org/pictograms/7/7_300.png"] = httpx.Response(200, content=b"\x89PNG\r\n\x1a\n" + b"0" * (3 * 1024 * 1024))
    with pytest.raises(BankError) as error:
        banks.image("arasaac", "7", 300)
    assert error.value.status == 413


def test_openverse_licences_and_unknown_images(net):
    routes, _ = net
    good, bad = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    routes["https://api.openverse.org/v1/images/?"] = j({"results": [
        {"id": good, "license": "by", "license_version": "4.0", "title": "<b>Gat</b>", "thumbnail": "https://cdn.example/t.jpg"},
        {"id": bad, "license": "by-nc"}, {"id": "x", "license": "by"}]})
    routes["https://cdn.example/t.jpg"] = httpx.Response(200, content=JPEG)
    banks = Banks()
    items = banks.search("openverse", "gat")["items"]
    assert [i["id"] for i in items] == [good] and items[0]["title"] == "Gat" and items[0]["license"] == "CC BY 4.0"
    assert banks.image("openverse", good, 300)[1] == "image/jpeg"
    with pytest.raises(BankError):
        banks.image("openverse", "not-a-uuid", 300)


def test_ssrf_private_hosts_http_and_redirects(net, monkeypatch):
    routes, calls = net
    row = {"id": "33333333-3333-3333-3333-333333333333", "license": "cc0"}
    banks = Banks()
    for thumb in ("https://internal.example/x", "http://cdn.example/x.jpg"):
        routes["https://api.openverse.org/v1/images/?"] = j({"results": [{**row, "thumbnail": thumb}]})
        banks.cache.clear()
        item = banks.search("openverse", "a")["items"][0]
        monkeypatch.setattr("edutictac_banks.net.resolve", lambda host: [(0, 0, 0, "", ("10.0.0.5" if host.startswith("internal") else testing.PUBLIC_IP, 443))])
        with pytest.raises(BankError):
            banks.image("openverse", item["id"], 300)
    routes["https://cdn.example/redir.jpg"] = httpx.Response(302, headers={"location": "https://internal.example/x"})
    routes["https://api.openverse.org/v1/images/?"] = j({"results": [{**row, "id": "44444444-4444-4444-4444-444444444444", "thumbnail": "https://cdn.example/redir.jpg"}]})
    item = banks.search("openverse", "b")["items"][0]
    with pytest.raises(BankError):
        banks.image("openverse", item["id"], 300)
    assert not any("internal.example" in call for call in calls)


def test_dns_rebinding_one_resolution_pinned_ip(net, monkeypatch):
    routes, _ = net
    resolved, dialed = [], []
    answers = iter([[(0, 0, 0, "", ("93.184.216.34", 443))], [(0, 0, 0, "", ("127.0.0.1", 443))]])
    monkeypatch.setattr("edutictac_banks.net.resolve", lambda host: resolved.append(host) or next(answers))
    import edutictac_banks.net as network
    real = network.http_client()

    def transport(request: httpx.Request):
        dialed.append(request.url.host)
        return httpx.Response(200, json=[])

    monkeypatch.setattr(network, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(transport), follow_redirects=False))
    Banks().search("arasaac", "sol")
    assert resolved == ["api.arasaac.org"] and dialed == ["93.184.216.34"]
    answers = iter([[(0, 0, 0, "", ("93.184.216.34", 443)), (0, 0, 0, "", ("10.0.0.8", 443))]])
    with pytest.raises(BankError):
        Banks().search("arasaac", "sol")
    real.close()


@pytest.mark.parametrize("payload", [
    b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><path d="M0 0"/></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0" fill="url(https://evil.test/x)"/></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://evil.test/x.png"/></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div/></foreignObject></svg>',
    b'<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg"/>',
    b'<html><body>no es svg</body></html>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><style>*{}</style></svg>',
])
def test_svg_sanitizer_rejects_active_content(payload):
    with pytest.raises(BankError):
        sanitize_svg(payload)


def test_svg_sanitizer_keeps_shapes():
    out = sanitize_svg(SVG)
    assert b"<path" in out and b"script" not in out


def test_icons_terms_and_media_type(net):
    routes, calls = net
    routes["https://api.iconify.design/search"] = lambda req: j({"icons": ["tabler:scissors", "lucide:scissors", "mdi:evil", "bad"]})
    assert english_terms("Tijeras") == english_terms("tisores") == ["scissors"]
    assert Banks().search("icons", "tijeras")["items"][0]["media_type"] == "image/svg+xml"
    assert Banks(icon_media_type="image/png").search("icons", "tijeras")["items"][0]["media_type"] == "image/png"
    items = Banks().search("icons", "tijeras")["items"]
    assert [i["id"] for i in items] == ["tabler:scissors", "lucide:scissors"] and any("query=scissors" in c for c in calls)


def test_sound_bank_limits_prefix_and_download(net):
    routes, calls = net
    good = "55555555-5555-5555-5555-555555555555"

    def row(i, **extra):
        return {"id": i, "license": "by", "license_version": "4.0", "source": "freesound", "filetype": "ogg", "duration": 3000,
                "url": "https://cdn.freesound.org/s.ogg", "title": "Plof", "creator": "Eva", **extra}

    routes["https://api.openverse.org/v1/audio/?"] = j({"results": [
        row(good), row("66666666-6666-6666-6666-666666666666", filesize=9_000_000),
        row("77777777-7777-7777-7777-777777777777", license="by-nc"),
        row("88888888-8888-8888-8888-888888888888", url="https://evil.test/a.ogg"),
        row("99999999-9999-9999-9999-999999999999", duration=50_000)]})
    routes["https://cdn.freesound.org/s.ogg"] = httpx.Response(200, content=b"OggS" + b"0" * 100)
    banks = Banks(sound_prefix="/api/audio-banks", sound_suffix="preview", max_sound_bytes=10 * 1024 * 1024)
    items = banks.search("openverse-audio", "plof", "es", max_seconds=30)["items"]
    # El de 9 MB cabe en el tope de 10 MiB; el de 50 s supera los 30 s pedidos; los NC y de otros anfitriones se descartan.
    assert [i["id"] for i in items] == [good, "66666666-6666-6666-6666-666666666666"]
    assert [i["id"] for i in Banks().search("openverse-audio", "plof", "es", max_seconds=30)["items"]] == [good]  # tope por defecto: 2 MiB
    assert items[0]["preview_url"] == f"/api/audio-banks/openverse-audio/{good}/preview" and items[0]["kind"] == "sound"
    assert banks.image("openverse-audio", good, 500) == (b"OggS" + b"0" * 100, "audio/ogg")
    with pytest.raises(BankError) as error:
        banks.image("openverse-audio", good, 300)
    assert error.value.status == 404
    routes["https://cdn.freesound.org/s.ogg"] = httpx.Response(302, headers={"location": "https://evil.test/a.ogg"})
    with pytest.raises(BankError):
        banks.image("openverse-audio", good, 500)
    assert not any("evil.test" in c for c in calls)


def test_import_asset_returns_credit_and_title(net):
    routes, _ = net
    banks = Banks()
    routes["https://static.arasaac.org/pictograms/9/9_500.png"] = httpx.Response(200, content=PNG)
    data, media, credit, title = banks.import_asset("arasaac", 9)
    assert (data, media) == (PNG, "image/png") and "ARASAAC" in credit and "arasaac.org/pictograms/9" in credit
    good = "11111111-1111-1111-1111-111111111111"
    routes[f"https://api.openverse.org/v1/images/{good}/"] = j({"id": good, "license": "by", "license_version": "4.0", "title": "Gat", "creator": "Ana",
                                                               "url": "https://cdn.example/big.jpg", "thumbnail": "https://cdn.example/t.jpg"})
    routes["https://cdn.example/big.jpg"] = httpx.Response(200, content=JPEG)
    data, media, credit, title = banks.import_asset("openverse", good)
    assert media == "image/jpeg" and "Ana" in credit and title == "Gat"
    with pytest.raises(BankError):
        banks.credit_of("openverse", "no-es-uuid")
    assert "Iconify" in banks.credit_of("icons", "lucide:home")


def symbol(identifier, text, picto=6135, symbolset=13, host="globalsymbols.com"):
    return {"id": identifier, "text": text, "picto": {"id": picto, "symbolset_id": symbolset, "native_format": "svg",
                                                     "image_url": f"https://{host}/uploads/{picto}.svg"}}


def test_mulberry_search_dedupes_and_ignores_other_sets_and_hosts(net):
    routes, calls = net
    routes["https://globalsymbols.com/api/v1/labels/search"] = j([
        symbol(1, "Bien comer", 9), symbol(2, "comer , para", 10), symbol(3, "comer , para", 10),
        symbol(6, "recomer", 13), symbol(4, "comer", 11, symbolset=81), symbol(5, "comer", 12, host="evil.example")])
    items = Banks().search("mulberry", "comer", "es")["items"]
    assert [(item["id"], item["title"]) for item in items] == [(2, "Comer"), (1, "Bien comer")]
    assert items[0]["license"] == "CC BY-SA 4.0" and "Steve Lee" in items[0]["credit"]
    assert "language=spa" in calls[0]


def test_mulberry_valencian_word_falls_back_to_english(net):
    routes, _ = net
    routes["https://globalsymbols.com/api/v1/labels/search"] = lambda request: j(
        [symbol(8, "Scissors", 20)] if request.url.params["language"] == "eng" and request.url.params["query"] == "scissors" else [])
    assert [(item["id"], item["title"]) for item in Banks().search("mulberry", "tisores", "va")["items"]] == [(8, "Tisores")]
    assert Banks().search("mulberry", "paraulainventada", "va")["items"] == []


def test_mulberry_image_is_flattened_and_sanitized(net):
    routes, _ = net
    base = "https://globalsymbols.com/api/v1/labels/"
    svg = "https://globalsymbols.com/uploads/"
    routes[base + "1"] = j(symbol(1, "Agua", 101))
    routes[svg + "101"] = httpx.Response(200, content=(
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9" overflow="visible"><style>.a{fill:#fff}.a,.b{stroke:#000}</style>'
        b'<path class="a" d="M0 0h9"/><path class="b" fill="none" d="M1 1h9"/></svg>'))
    data, kind = Banks().image("mulberry", "1", 300)
    assert kind == "image/svg+xml" and b"class" not in data and b"<style" not in data
    assert b'fill="#fff"' in data and data.count(b'stroke="#000"') == 2
    for number, bad in enumerate((b"<script>alert(1)</script>", b"<style>@import url(https://x.example)</style>",
                                  b"<style>.a{fill:url(https://x.example/a)}</style><path class='a' d='M0 0'/>",
                                  b"<path onload='x()' d='M0 0'/>"), 2):
        routes[base + str(number)] = j(symbol(number, "x", 100 + number))
        routes[svg + str(100 + number)] = httpx.Response(200, content=b'<svg xmlns="http://www.w3.org/2000/svg">' + bad + b"</svg>")
        with pytest.raises(BankError):
            Banks().image("mulberry", str(number), 300)


def photo(code, number=5, host="inaturalist-open-data.s3.amazonaws.com"):
    return {"id": number, "license_code": code, "url": f"https://{host}/photos/{number}/square.jpg",
            "attribution": "(c) Ana Pi, some rights reserved (CC BY)"}


def test_inaturalist_prefers_exact_common_names_and_free_photos(net):
    routes, calls = net
    routes["https://api.inaturalist.org/v1/taxa/autocomplete"] = j({"results": [
        {"id": 43584, "name": "Homo sapiens", "matched_term": "gat"}, {"id": 9, "name": "Accipiter", "matched_term": "gat"},
        {"id": 1, "name": "Felis catus", "matched_term": "Gat", "preferred_common_name": "Gat",
         "observations_count": 5000},
        {"id": 2, "name": "Scyliorhinus", "matched_term": "Peix gat"}, {"id": 3, "name": "Ulex", "matched_term": "Gatosa"}]})
    routes["https://api.inaturalist.org/v2/observations?"] = j({"results": [
        {"id": 70, "place_guess": "Casa meua", "taxon": {"name": "Felis catus", "preferred_common_name": "gat"},
         "photos": [photo("cc-by-nc", 4), photo("cc-by", 5)]},
        {"id": 71, "photos": [photo(None)]}, {"id": 72, "photos": [photo("cc0", 6, "evil.example")]}]})
    banks = Banks()
    items = banks.search("inaturalist", "gat", "va")["items"]
    assert [(item["id"], item["title"], item["license"]) for item in items] == [(70, "Gat", "CC BY 4.0")]
    assert items[0]["credit"] == "Ana Pi · CC BY 4.0 · iNaturalist · https://www.inaturalist.org/observations/70"
    query = httpx.URL(calls[-1]).params
    assert query["taxon_id"] == "1" and query["without_taxon_id"] == "43584" and query["locale"] == "ca"
    assert "Casa meua" not in str(banks.cache)
    routes["https://inaturalist-open-data.s3.amazonaws.com/photos/5/large.jpg"] = httpx.Response(200, content=JPEG)
    assert banks.import_asset("inaturalist", 70)[:2] == (JPEG, "image/jpeg")


def test_inaturalist_rejects_people_and_unlicensed_photos_by_id(net):
    routes, _ = net
    url = "https://api.inaturalist.org/v2/observations/"
    routes[url + "80"] = j({"results": [{"id": 80, "taxon": {"id": 43584}, "photos": [photo("cc0")]}]})
    routes[url + "81"] = j({"results": [{"id": 81, "taxon": {"id": 1}, "photos": [photo("cc-by-nc")]}]})
    for identifier, status in (("80", 404), ("81", 404), ("../x", 422)):
        with pytest.raises(BankError) as error:
            Banks().image("inaturalist", identifier, 500)
        assert error.value.status == status


def test_inaturalist_shows_reference_photos_then_annotated_ones_then_the_rest(net):
    routes, calls = net
    routes["https://api.inaturalist.org/v1/taxa/autocomplete"] = j({"results": [
        {"id": 51, "name": "Solanum", "preferred_common_name": "Tomaquera", "observations_count": 5000, "iconic_taxon_name": "Plantae"}]})
    routes["https://api.inaturalist.org/v2/taxa/51"] = j({"results": [{"id": 51, "taxon_photos": [
        {"photo": photo("cc-by-nc", 1)}, {"photo": photo("cc-by-sa", 2)}, {"photo": None}, {"photo": photo("cc0", 6)}, {"photo": photo("cc0", 7)}]}]})

    def observations(request):
        annotated = request.url.params.get("term_id") == "12"
        return j({"results": [{"id": 90, "photos": [photo("cc0", 3)]}] if annotated else
                  [{"id": 91, "photos": [photo("cc-by", 4)]}, {"id": 90, "photos": [photo("cc0", 3)]}]})
    routes["https://api.inaturalist.org/v2/observations?"] = observations
    items = Banks().search("inaturalist", "tomaquera", "va")["items"]
    assert [item["id"] for item in items] == ["t51-2", "t51-6", 90, 91]
    assert items[0]["title"] == "Tomaquera" and items[0]["credit"].endswith("https://www.inaturalist.org/photos/2")
    routes["https://inaturalist-open-data.s3.amazonaws.com/photos/2/large.jpg"] = httpx.Response(200, content=JPEG)
    assert Banks().import_asset("inaturalist", "t51-2")[2].startswith("Ana Pi · CC BY-SA 4.0")  # without the search cache
    for identifier, status in (("t51-1", 404), ("t43584-2", 404), ("t51", 422), ("t51-2/x", 422)):
        with pytest.raises(BankError) as error:
            Banks().image("inaturalist", identifier, 500)
        assert error.value.status == status


def test_inaturalist_works_without_reference_photos_and_asks_for_live_animals(net):
    routes, calls = net
    routes["https://api.inaturalist.org/v1/taxa/autocomplete"] = j({"results": [
        {"id": 7, "name": "Canis", "preferred_common_name": "Gos", "observations_count": 5000, "iconic_taxon_name": "Mammalia"}]})
    routes["https://api.inaturalist.org/v2/taxa/"] = httpx.Response(500)
    routes["https://api.inaturalist.org/v2/observations?"] = j({"results": [{"id": 5, "photos": [photo("cc0", 5)]}]})
    assert [item["id"] for item in Banks().search("inaturalist", "gos", "va")["items"]] == [5]
    assert any(httpx.URL(call).params.get("term_id") == "17" for call in calls)


class Body(httpx.SyncByteStream):
    """Cuerpo que llega a trozos, como en una conexión real."""

    def __init__(self, chunks):
        self.chunks = chunks

    def __iter__(self):
        yield from self.chunks


def test_compressed_bodies_are_neither_requested_nor_expanded(net):
    routes, _ = net
    asked, bomb = [], gzip.compress(gzip.compress(bytes(8 * 1024 * 1024)))

    def reply(request):
        asked.append(request.headers["accept-encoding"])
        return httpx.Response(200, headers={"content-encoding": "gzip, gzip"}, stream=Body([bomb]))
    routes["https://static.arasaac.org/pictograms/5/5_300.png"] = reply
    with pytest.raises(BankError) as error:
        Banks().image("arasaac", "5", 300)
    # `bank_too_large` significaría que se ha descomprimido entero antes de mirar el tamaño.
    assert error.value.code == "bank_unavailable" and asked == ["identity"]


def test_slow_downloads_have_a_total_deadline(net, monkeypatch):
    import edutictac_banks.net as network
    routes, _ = net
    clock = iter(range(0, 100_000, 10))  # cada mirada al reloj, 10 s: ninguna lectura llega al límite por sí sola
    monkeypatch.setattr(network, "time", type("Clock", (), {"monotonic": staticmethod(lambda: next(clock))}), raising=False)
    routes["https://static.arasaac.org/pictograms/5/5_300.png"] = lambda request: httpx.Response(200, stream=Body([PNG] + [b"0"] * 50))
    with pytest.raises(BankError) as error:
        Banks().image("arasaac", "5", 300)
    assert (error.value.status, error.value.code) == (504, "bank_timeout")


@pytest.mark.parametrize("address, public", [
    ("93.184.216.34", True), ("2606:4700::1", True), ("64:ff9b::5db8:d822", True),
    ("64:ff9b::7f00:1", False), ("64:ff9b::a00:5", False),  # NAT64 de 127.0.0.1 y 10.0.0.5
    ("fec0::1", False), ("224.0.0.1", False), ("ff0e::1", False),
    ("::ffff:127.0.0.1", False), ("2002:a00:5::1", False), ("::1", False), ("fd7a:115c:a1e0::1", False), ("100.64.1.1", False),
    ("169.254.169.254", False)])
def test_only_public_addresses(monkeypatch, address, public):
    from edutictac_banks import check_url
    monkeypatch.setattr("edutictac_banks.net.resolve", lambda host: [(0, 0, 0, "", (address, 443))])
    if public:
        assert check_url("https://cdn.example/x")[1] == address
    else:
        with pytest.raises(BankError):
            check_url("https://cdn.example/x")


@pytest.mark.parametrize("payload", [
    b"<!--" + b"a" * 5000 + b'--><!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg"><title>&x;</title></svg>',
    '<?xml version="1.0" encoding="utf-16"?><!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg"/>'.encode("utf-16"),
], ids=["after-long-comment", "utf-16"])
def test_svg_doctype_is_rejected_wherever_it_is(payload):
    from edutictac_banks.svg import flatten_svg
    for function in (sanitize_svg, flatten_svg):
        with pytest.raises(BankError):
            function(payload)


@pytest.mark.parametrize("value", ["u\\72l(https://evil.test/x)", "\\75rl(https://evil.test/x)", "image-set('https://evil.test/x' 1x)",
                                   "-webkit-image-set('https://evil.test/x' 1x)", "src('https://evil.test/x')", "var(--x)"])
def test_svg_css_values_cannot_load_external_resources(value):
    with pytest.raises(BankError):
        sanitize_svg(f'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0" mask="{value}"/></svg>'.encode())


def test_svg_keeps_local_references_colours_and_transforms():
    out = sanitize_svg(b'<svg xmlns="http://www.w3.org/2000/svg"><path id="a (1)" d="M0 0" fill="url(#g)" stroke="rgba(0, 0, 0, .5)" '
                       b'transform="translate(1 2) rotate(45) skewX(3)"/></svg>')
    assert b"url(#g)" in out and b"rgba(0, 0, 0, .5)" in out and b"skewX(3)" in out


def test_svg_class_rules_are_read_in_linear_time():
    import time
    from edutictac_banks.svg import flatten_svg
    start = time.monotonic()
    with pytest.raises(BankError):  # sin `{`: con la expresión anterior, cada `.a` triplicaba el tiempo
        flatten_svg(b'<svg xmlns="http://www.w3.org/2000/svg"><style>' + b".a  " * 13 + b"</style></svg>")
    assert time.monotonic() - start < 0.2
    out = flatten_svg(b'<svg xmlns="http://www.w3.org/2000/svg"><style> .a , .b{fill:#fff;stroke:#000}\n.c{fill:red} </style>'
                      b'<path class="b"/><path class="c"/></svg>')
    assert out.count(b'fill="#fff" stroke="#000"') == 1 and out.count(b'fill="red"') == 1


def test_mulberry_limits_css_work_across_style_blocks():
    from edutictac_banks.svg import flatten_svg

    style = b"<style>" + b".a{fill:red}" * 500 + b"</style>"
    start = b'<svg xmlns="http://www.w3.org/2000/svg">' + style * 2
    path = b'<path class="a"/>'
    assert flatten_svg(start + path * 1000 + b"</svg>").count(b'fill="red"') == 1000
    with pytest.raises(BankError) as error:
        flatten_svg(start + path * 1001 + b"</svg>")
    assert (error.value.status, error.value.code) == (502, "bank_invalid_image")


def test_deeply_nested_svg_is_a_bank_error():
    from edutictac_banks.svg import flatten_svg
    for function in (sanitize_svg, flatten_svg):
        with pytest.raises(BankError):
            function(b'<svg xmlns="http://www.w3.org/2000/svg">' + b"<g>" * 5000 + b"</g>" * 5000 + b"</svg>")
    assert sanitize_svg(b'<svg xmlns="http://www.w3.org/2000/svg">' + b"<g>" * 50 + b"</g>" * 50 + b"</svg>")


@pytest.mark.parametrize("raw, clean", [
    ("&lt;img src=x onerror=alert(1)&gt; Anna", "Anna"), ("<a title='<x>'>Anna</a>", "Anna"),
    ("Anna <img src=x onerror=alert(1) ", "Anna img src=x onerror=alert(1)"), ("&lt;<b>script&gt;Anna", "< script>Anna"),
    ("Aigua &amp; sal, 1 &lt; 2 > 0, I <3 U", "Aigua & sal, 1 < 2 > 0, I <3 U"), (None, "")])
def test_plain_text_never_gives_back_tags(raw, clean):
    from edutictac_banks import plain
    assert plain(raw) == clean


def test_arasaac_keywords_and_licence_versions_are_plain_text(net):
    routes, _ = net
    routes["https://api.arasaac.org/api/pictograms/es/search/a"] = j([
        {"_id": 1, "keywords": [{"keyword": "<img src=x onerror=alert(1)>gat"}], "tags": ["<b>animal</b>"]}])
    item = Banks().search("arasaac", "a")["items"][0]
    assert (item["title"], item["keywords"], item["topics"]) == ("gat", ["gat"], ["animal"])
    routes["https://api.openverse.org/v1/images/?"] = j({"results": [
        {"id": "11111111-1111-1111-1111-111111111111", "license": "by", "license_version": "<i>4.0</i>", "creator": "Eva"}]})
    item = Banks().search("openverse", "<b>gat</b>")["items"][0]
    assert (item["title"], item["license"], item["credit"]) == ("gat", "CC BY 4.0", "Eva · CC BY 4.0")


def test_links_of_results_are_only_web_addresses(net):
    routes, _ = net
    row = {"id": "11111111-1111-1111-1111-111111111111", "license": "by"}
    for bad in ("javascript:alert(1)", " JavaScript:alert(1)", "data:text/html,x", 'https://a.test/"onclick="x', "//a.test", None):
        routes["https://api.openverse.org/v1/images/?"] = j({"results": [{**row, "foreign_landing_url": bad, "license_url": bad}]})
        item = Banks().search("openverse", "a")["items"][0]
        assert item["source_url"] == item["license_url"] == "https://openverse.org"
    good = "http://museu.example/obra?id=1&l'any"
    routes["https://api.openverse.org/v1/images/?"] = j({"results": [{**row, "foreign_landing_url": good}]})
    assert Banks().search("openverse", "a")["items"][0]["source_url"] == good


@pytest.mark.parametrize("location", ["https://cdn.example:99999/x", "https://[mal", "https://" + "a" * 70 + ".example/x", "https://ñ.example/x"])
def test_malformed_redirects_are_bank_errors(net, monkeypatch, location):
    import socket
    routes, _ = net
    monkeypatch.setattr("edutictac_banks.net.resolve", lambda host: host.encode("idna") and socket.getaddrinfo(testing.PUBLIC_IP, 443))
    routes["https://static.arasaac.org/pictograms/5/5_300.png"] = httpx.Response(302, headers={"location": location.encode()})
    with pytest.raises(BankError):
        Banks().image("arasaac", "5", 300)


def test_malformed_provider_data_is_a_bank_error_or_is_skipped(net):
    routes, _ = net
    routes["https://api.arasaac.org/"] = httpx.Response(200, content=b"[" * 100_000)
    with pytest.raises(BankError):
        Banks().search("arasaac", "sol")
    routes["https://api.openverse.org/v1/audio/?"] = j({"results": [
        {"id": "55555555-5555-5555-5555-555555555555", "license": "by", "source": "freesound", "filetype": "ogg", "url": "https://[mal"}]})
    assert Banks().search("openverse-audio", "plof")["items"] == []


@pytest.mark.parametrize("provider", ["arasaac", "mulberry", "wikimedia", "met"])
@pytest.mark.parametrize("identifier", ["²", "9" * 5000, "0", "-1", "", "7\n"])
def test_numeric_identifiers(net, provider, identifier):
    with pytest.raises(BankError) as error:
        Banks().image(provider, identifier, 300)
    assert (error.value.status, error.value.code) == (422, "bank_invalid_id")


@pytest.mark.parametrize("redirect", [False, True])
def test_expired_download_stops_at_headers_even_without_a_body(net, monkeypatch, redirect):
    import edutictac_banks.net as network

    routes, calls = net
    now = 0
    monkeypatch.setattr(network, "time", type("Clock", (), {"monotonic": staticmethod(lambda: now)}))

    def reply(request):
        nonlocal now
        now = network.TOTAL_TIMEOUT + 1
        if redirect:
            return httpx.Response(302, headers={"location": "/next"})
        return httpx.Response(200, stream=Body([]))

    routes["https://cdn.example/start"] = reply
    with pytest.raises(BankError) as error:
        network.safe_get("https://cdn.example/start")
    assert (error.value.status, error.value.code) == (504, "bank_timeout")
    assert calls == ["https://cdn.example/start"]


@pytest.mark.parametrize("title", ["1 &lt; 2 &gt; 0", "1 < 2 > 0", "1 &lt; 2 > 0"])
def test_search_and_import_decode_titles_once(net, title):
    routes, _ = net
    identifier = "11111111-1111-1111-1111-111111111111"
    routes["https://api.openverse.org/v1/images/?"] = j({"results": [
        {"id": identifier, "license": "by", "title": title}]})
    banks = Banks()
    item = banks.search("openverse", "mates")["items"][0]
    assert item["title"] == banks.title_of("openverse", identifier) == "1 < 2 > 0"


def test_icon_keywords_are_plain_text_even_for_unknown_terms(net):
    routes, _ = net
    routes["https://api.iconify.design/search"] = j({"icons": ["tabler:sun"]})
    item = Banks().search("icons", "<b>sol</b>")["items"][0]
    assert item["keywords"] == ["sol"]


def test_mulberry_limits_css_declarations_as_well_as_rules():
    from edutictac_banks.svg import flatten_svg

    body = b"".join(b"--a%d:1;" % number for number in range(2000))
    with pytest.raises(BankError) as error:
        flatten_svg(b'<svg xmlns="http://www.w3.org/2000/svg"><style>.a{' + body + b"}</style>" + b'<g class="a"/>' * 3000 + b"</svg>")
    assert (error.value.status, error.value.code) == (502, "bank_invalid_image")
