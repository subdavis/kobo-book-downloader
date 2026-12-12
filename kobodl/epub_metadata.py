# =============================================================================
# EPUB metadata enrichment for kobodl
# Last documentation revision: 2026-12-09
#
# PURPOSE AND SCOPE
# Kobo's library API often supplies bibliographic information that is missing
# from the downloaded EPUB. Preserve that information for offline cataloguing
# and import into library managers such as Calibre, without extra API calls or
# third-party dependencies. The input is the BookMetadata dictionary already
# obtained by the caller, not the complete library response.
#
# Only the selected OPF package document is edited. The archive is rebuilt
# when needed, so its binary representation may change even though the other
# members' uncompressed contents are copied unchanged. This module does not
# download or replace covers, alter reading content, or implement DRM handling.
# It does not update title, author, language, or account-specific identifiers.
#
# FIELD POLICY
#   Isbn                -> dc:identifier (checksum validated; keep conflicts)
#   Slug                -> kobo and kobo_slug identifiers (keep conflicts)
#   RevisionId          -> kobo_revision
#   CrossRevisionId     -> kobo_crossrevision
#   WorkId              -> kobo_work
#   CoverImageUrl       -> kobo_coverimageurl (raw protocol-relative URL)
#   Description         -> dc:description (fill missing/empty only)
#   Publisher.Name      -> dc:publisher (prefer supplied Kobo value)
#   PublicationDate     -> dc:date (prefer supplied Kobo calendar date)
#   Series.Name         -> series / collection metadata
#   Series.NumberFloat  -> series position (fallback: Series.Number)
# Missing incoming values do not intentionally clear existing metadata.
# Existing package identity (unique-identifier and its referenced identifier)
# is not reassigned. Custom identifiers are cataloguing conventions, not a
# guarantee that every EPUB reader or metadata importer understands them.
#
# HISTORY (local development milestones, not upstream release tags)
# 2026-12-09  v1  ISBN insertion and validation.
# 2026-12-09  v2  Publisher, date, Kobo identifiers, series; one archive pass.
# 2026-12-09  v3  Missing descriptions and original cover image URL.
# 2026-12-09  v3 documentation revision: comments only; no logic changes.
# Dates for v1-v3 are recorded at day precision from the development session.
# Git remains the authoritative record of subsequent code changes.
#
# MAINTENANCE / FUTURE WORK (not implemented here)
# - Consider opt-in enrichment and configurable overwrite policies for upstream.
# - Test actual importer behavior across Calibre versions and EPUB validators.
# - Kobo slugs can change; UUID stability and public URL mappings are unverified.
# - Full synopsis retrieval and cover replacement belong in separate features.
# - Large archives could benefit from streaming copies and bounded validation.
# - Signed packages, multiple rootfiles, malformed XML and unusual metadata
#   layouts need separate compatibility testing; this is not an EPUB validator.
# - Keep regression fixtures synthetic: never commit account IDs, download
#   tokens, full library exports or copyrighted ebook payloads.
# =============================================================================

"""Enrich EPUB bibliographic metadata without changing reading content."""

from datetime import date
from html.parser import HTMLParser
import os
import re
import shutil
import tempfile
from xml.dom import minidom
from zipfile import ZipFile

# Use namespace URIs rather than assuming the source document uses dc/opf prefixes.
DC = 'http://purl.org/dc/elements/1.1/'
OPF = 'http://www.idpf.org/2007/opf'
CONTAINER = 'urn:oasis:names:tc:opendocument:xmlns:container'
XMLNS = 'http://www.w3.org/2000/xmlns/'


# Accept ISBN-13 (978/979) and ISBN-10, including the ISBN-10 X check digit.
# The checksum checks syntax, not whether the ISBN belongs to this edition.
# TODO: the current raw regex uses a doubled backslash before s; audit whitespace
# normalization separately rather than changing behavior in a documentation patch.
def normalize_isbn(value):
    isbn = re.sub(r'[\\s-]', '', str(value or '')).upper()
    if re.fullmatch(r'97[89][0-9]{10}', isbn):
        if sum(int(c) * (1 if i % 2 == 0 else 3)
               for i, c in enumerate(isbn)) % 10 == 0:
            return isbn
    elif re.fullmatch(r'[0-9]{9}[0-9X]', isbn):
        if sum((10 if c == 'X' else int(c)) * (10 - i)
               for i, c in enumerate(isbn)) % 11 == 0:
            return isbn
    return None


def add_isbn(path, value):
    """Backward-compatible ISBN-only entry point."""
    return enrich_metadata(path, {'Isbn': value}).get('isbn', 'invalid')


def enrich_metadata(path, book):
    """Write available bibliographic metadata in one atomic archive update.

    Preserve package identity and existing valid ISBNs. Kobo publisher/date
    are authoritative for this export; absent fields never clear metadata.
    """
    # The return mapping is sparse: absent/unchanged fields may have no entry.
    # Statuses used by the caller: added, updated, existing, conflict, invalid.
    # Any exception is handled by the download integration, not hidden here.
    isbn = normalize_isbn(book.get('Isbn'))
    results = {}
    path = os.path.abspath(path)
    temp = None
    try:
        with ZipFile(path, 'r') as source:
            # Resolve the actual package path via the standard container manifest;
            # do not assume OEBPS/content.opf. Select only the first matching rootfile.
            # A missing rootfile, missing metadata element or invalid XML raises an error.
            container = minidom.parseString(source.read('META-INF/container.xml'))
            roots = container.getElementsByTagNameNS(CONTAINER, 'rootfile')
            root = next((r for r in roots if r.getAttribute('media-type')
                         == 'application/oebps-package+xml'), None)
            if root is None:
                raise ValueError('EPUB package document not found')
            opf_path = root.getAttribute('full-path')
            doc = minidom.parseString(source.read(opf_path))
            package = doc.documentElement
            metadata = package.getElementsByTagNameNS(OPF, 'metadata')[0]

            # Discover existing valid ISBNs in URN, explicit scheme and bare forms.
            # Conservatively keep a different valid ISBN instead of silently relabelling
            # a possibly different edition. ISBN-10 and ISBN-13 are not equated here.
            existing = set()
            for node in metadata.getElementsByTagNameNS(DC, 'identifier'):
                raw = ''.join(c.data for c in node.childNodes
                              if c.nodeType in (c.TEXT_NODE, c.CDATA_SECTION_NODE)).strip()
                scheme = node.getAttributeNS(OPF, 'scheme').lower()
                if raw.lower().startswith('urn:isbn:'):
                    raw = raw[9:]
                elif raw.lower().startswith('isbn:'):
                    raw = raw[5:]
                elif scheme != 'isbn':
                    # Bare valid ISBNs are commonly used as package identifiers.
                    if not normalize_isbn(raw):
                        continue
                normalized = normalize_isbn(raw)
                if normalized:
                    existing.add(normalized)

            # EPUB 2 uses opf:scheme attributes; EPUB 3 uses textual identifier prefixes
            # for custom keys as a Calibre-oriented convention. Other version values take
            # the EPUB 3 branch; no formal version validation is performed.
            epub2 = package.getAttribute('version').startswith('2')

            # Local DOM helpers share the current package context. Namespace-aware lookup
            # handles arbitrary prefixes; text() reads direct text/CDATA, not nested markup.
            def nodes(local):
                return list(metadata.getElementsByTagNameNS(DC, local))

            def text(node):
                return ''.join(c.data for c in node.childNodes
                               if c.nodeType in (c.TEXT_NODE, c.CDATA_SECTION_NODE)).strip()

            # Ignore non-string values and strip common boundary whitespace, including
            # zero-width spaces observed in publisher names. Do not normalize internal text.
            def clean(value):
                return value.strip('\u200b \t\r\n') if isinstance(value, str) else ''

            # Explicit namespace declarations make newly created nodes self-contained.
            # DOM text nodes escape XML special characters during serialization.
            def new_dc(local, value):
                node = doc.createElementNS(DC, 'dc:' + local)
                node.setAttributeNS(XMLNS, 'xmlns:dc', DC)
                node.appendChild(doc.createTextNode(value))
                metadata.appendChild(node)
                return node

            # Replace child content but retain element attributes (including IDs/refinements).
            def set_text(node, value):
                while node.firstChild:
                    node.removeChild(node.firstChild)
                node.appendChild(doc.createTextNode(value))

            def opf_attr(node, name, value):
                node.setAttributeNS(XMLNS, 'xmlns:opf', OPF)
                node.setAttributeNS(OPF, 'opf:' + name, value)

            # Recognize both legacy scheme attributes and key:value forms. Only the first
            # matching identifier is considered; conflicting values are deliberately retained.
            # No existing identifier or package unique-identifier pointer is reassigned.
            def identifier(key, value):
                if not value:
                    return
                for node in nodes('identifier'):
                    raw = text(node)
                    scheme = node.getAttributeNS(OPF, 'scheme').lower()
                    if scheme == key or raw.lower().startswith(key + ':'):
                        old = raw.split(':', 1)[1] if raw.lower().startswith(key + ':') else raw
                        results[key] = 'existing' if old == value else 'conflict'
                        return
                node = new_dc('identifier', value if epub2 else key + ':' + value)
                if epub2:
                    opf_attr(node, 'scheme', key)
                results[key] = 'added'

            # Keep ISBN handling separate from generic identifiers because it requires
            # checksum validation and recognizes additional existing representations.
            if not isbn:
                results['isbn'] = 'invalid'
            elif isbn in existing:
                results['isbn'] = 'existing'
            elif existing:
                results['isbn'] = 'conflict'
            else:
                node = new_dc('identifier', 'urn:isbn:' + isbn)
                if epub2:
                    opf_attr(node, 'scheme', 'ISBN')
                results['isbn'] = 'added'

            # Store Slug twice intentionally: kobo follows the existing Calibre plugin
            # convention, while kobo_slug explicitly preserves the source field semantics.
            # Keep UUIDs as opaque values; do not infer their stability or URL semantics.
            # A configurable storefront template can construct a link from the slug, e.g.
            # https://www.kobo.com/us/en/ebook/{id}, with ISBN search as a fallback.
            for key, field in (('kobo', 'Slug'), ('kobo_slug', 'Slug'),
                               ('kobo_revision', 'RevisionId'),
                               ('kobo_crossrevision', 'CrossRevisionId'),
                               ('kobo_work', 'WorkId')):
                identifier(key, clean(book.get(field)))

            # Calibre normalizes identifier keys to lowercase. Keep the URL
            # exactly as supplied, including its protocol-relative prefix.
            # The cover link is only a reference. For protocol-relative values, a Calibre
            # URL template of https:{id} supplies the scheme without duplicating slashes.
            # No URL validation, image fetch, or manifest change is performed.
            cover_url = book.get('CoverImageUrl')
            if isinstance(cover_url, str) and cover_url.strip():
                identifier('kobo_coverimageurl', cover_url)

            # Store HTML as XML text, not as child elements. The library API
            # may truncate HTML mid-paragraph; do not replace a useful existing
            # publisher description with this abbreviated fallback.
            # Use HTMLParser only to detect non-empty text, not to sanitize or repair HTML.
            # This tolerates many truncated descriptions. Script/style text and other
            # unusual markup are not specially excluded; this is a simple heuristic.
            class VisibleText(HTMLParser):
                def __init__(self):
                    super().__init__(convert_charrefs=True)
                    self.parts = []

                def handle_data(self, data):
                    self.parts.append(data)

            def has_description(value):
                parser = VisibleText()
                parser.feed(value)
                parser.close()
                return bool(''.join(parser.parts).strip('\u200b\xa0 \t\r\n'))

            # Existing descriptions may be escaped HTML, plain text, CDATA or child
            # elements. Preserve all existing descriptions if any has non-empty text.
            # Otherwise update the first existing node or append a new dc:description.
            # Calibre normally maps this field to Comments; importer behavior may vary.
            description = clean(book.get('Description'))
            if description and has_description(description):
                old = nodes('description')
                def existing_description(node):
                    return ''.join(c.toxml() if c.nodeType == c.ELEMENT_NODE
                                   else c.data if c.nodeType in (c.TEXT_NODE, c.CDATA_SECTION_NODE)
                                   else '' for c in node.childNodes)
                if not any(has_description(existing_description(n)) for n in old):
                    if old:
                        set_text(old[0], description)
                        results['description'] = 'updated'
                    else:
                        new_dc('description', description)
                        results['description'] = 'added'
                else:
                    results['description'] = 'existing'

            # Prefer the distributor-supplied publisher name over the first existing
            # publisher. The imprint is not a fallback. Additional publisher nodes remain.
            publisher = clean((book.get('Publisher') or {}).get('Name'))
            if publisher:
                old = nodes('publisher')
                if not old:
                    new_dc('publisher', publisher)
                    results['publisher'] = 'added'
                elif text(old[0]) != publisher:
                    set_text(old[0], publisher)
                    results['publisher'] = 'updated'

            # Use the first ten characters of Kobo's date, validating the calendar date.
            # Do not convert time zones or infer the first print publication date. The API
            # value may refer to this digital edition, a reissue, or another release event.
            pubdate = clean(book.get('PublicationDate'))[:10]
            try:
                pubdate = date.fromisoformat(pubdate).isoformat()
            except ValueError:
                pubdate = ''
            if pubdate:
                # Prefer an explicit EPUB 2 publication event, then an unqualified date.
                # Leave other event dates and EPUB 3 dcterms:modified metadata untouched.
                # An unqualified date may have ambiguous semantics; review overwrite policy
                # if upstream needs stricter preservation of publisher-supplied metadata.
                dates = nodes('date')
                candidates = [n for n in dates if n.getAttributeNS(OPF, 'event') == 'publication']
                if not candidates:
                    candidates = [n for n in dates if not n.getAttributeNS(OPF, 'event')]
                if not candidates:
                    node = new_dc('date', pubdate)
                    if epub2:
                        opf_attr(node, 'event', 'publication')
                    results['date'] = 'added'
                elif text(candidates[0]) != pubdate:
                    set_text(candidates[0], pubdate)
                    results['date'] = 'updated'

            # Prefer NumberFloat, falling back to Number when absent. Decimal avoids
            # binary float formatting artifacts; reject non-finite and extreme values.
            # A missing position leaves existing position metadata unchanged.
            series = book.get('Series') or {}
            name = clean(series.get('Name'))
            number = series.get('NumberFloat')
            if number is None:
                number = series.get('Number')
            try:
                from decimal import Decimal
                num = Decimal(str(number))
                number = format(num.normalize(), 'f') if num.is_finite() and abs(num) < 1000000 else None
            except (ArithmeticError, ValueError):
                number = None

            # EPUB 2: use Calibre's legacy name/content convention. Update only the first
            # matching meta node or create it if absent; other metadata is retained.
            def legacy_meta(key, value):
                for node in metadata.getElementsByTagNameNS(OPF, 'meta'):
                    if node.getAttribute('name') == key:
                        if node.getAttribute('content') != value:
                            node.setAttribute('content', value)
                            results[key] = 'updated'
                        return
                node = doc.createElementNS(OPF, 'meta' if not metadata.prefix else metadata.prefix + ':meta')
                node.setAttribute('name', key)
                node.setAttribute('content', value)
                metadata.appendChild(node)
                results[key] = 'added'

            if name and epub2:
                legacy_meta('calibre:series', name)
                if number is not None:
                    legacy_meta('calibre:series_index', number)
            # EPUB 3: use belongs-to-collection with collection-type and group-position
            # refinements. Prefer a collection with matching name, then a typed series.
            # A matching name could belong to a non-series collection; future work could
            # make selection stricter for books with multiple collections.
            elif name:
                def meta_nodes(prop):
                    return [n for n in metadata.getElementsByTagNameNS(OPF, 'meta')
                            if n.getAttribute('property') == prop]

                def add_meta(prop, value, ref=None):
                    node = doc.createElementNS(OPF, 'meta' if not metadata.prefix else metadata.prefix + ':meta')
                    node.setAttribute('property', prop)
                    if ref:
                        node.setAttribute('refines', '#' + ref)
                    node.appendChild(doc.createTextNode(value))
                    metadata.appendChild(node)
                    return node

                collections = meta_nodes('belongs-to-collection')
                collection = next((n for n in collections if text(n) == name), None)
                if collection is None:
                    collection = next((n for n in collections if n.getAttribute('id') and any(
                        t.getAttribute('refines') == '#' + n.getAttribute('id') and text(t) == 'series'
                        for t in meta_nodes('collection-type'))), None)
                if collection is None:
                    collection = add_meta('belongs-to-collection', name)
                    results['series'] = 'added'
                elif text(collection) != name:
                    set_text(collection, name)
                    results['series'] = 'updated'
                # Refinements require an ID. Reuse an existing ID or allocate a new one that
                # does not collide with IDs anywhere in the package document.
                ref = collection.getAttribute('id')
                if not ref:
                    used = {n.getAttribute('id') for n in doc.getElementsByTagName('*') if n.hasAttribute('id')}
                    ref = 'kobo-series'
                    i = 1
                    while ref in used:
                        ref = 'kobo-series-' + str(i)
                        i += 1
                    collection.setAttribute('id', ref)
                    results['series'] = 'updated'
                # Create or update refinements for this collection only. Do not remove an
                # existing group-position when Kobo has no usable series number.
                for prop, value in [('collection-type', 'series'), ('group-position', number)]:
                    if value is None:
                        continue
                    node = next((n for n in meta_nodes(prop) if n.getAttribute('refines') == '#' + ref), None)
                    if node is None:
                        add_meta(prop, value, ref)
                        results[prop] = 'added'
                    elif text(node) != value:
                        set_text(node, value)
                        results[prop] = 'updated'

            # Skip serialization/recompression entirely when there are no changes.
            # This makes repeated runs cheap and avoids rewriting unchanged archives.
            if not any(v in ('added', 'updated') for v in results.values()):
                return results
            updated = doc.toxml(encoding='utf-8')

            # Stage the replacement beside the source so os.replace normally operates
            # on the same filesystem. Keep the original intact until writing and checking
            # the temporary ZIP succeeds. This requires additional free disk space.
            fd, temp = tempfile.mkstemp(prefix='.metadata-', suffix='.epub',
                                        dir=os.path.dirname(path))
            os.close(fd)
            # Copy member order, ZIP metadata and archive comment using ZipInfo objects.
            # Only substitute the selected OPF bytes. Members are decompressed and
            # recompressed, not copied as raw compressed streams; each is read into memory.
            # ZIP signatures, external signatures and exact binary layout are not guaranteed.
            with ZipFile(temp, 'w') as target:
                target.comment = source.comment
                for info in source.infolist():
                    target.writestr(info, updated if info.filename == opf_path
                                    else source.read(info))

        # Check ZIP member CRCs before replacement (not EPUB schema validity).
        # Close both archives first, particularly for Windows file-lock behavior.
        # Preserve permission bits; ownership, timestamps and other filesystem metadata
        # are not explicitly preserved. Atomic replacement is not a durability guarantee
        # (no fsync), nor does this protect against concurrent writers.
        with ZipFile(temp, 'r') as check:
            if check.testzip() is not None:
                raise ValueError('Invalid output EPUB ZIP')
        shutil.copymode(path, temp)
        os.replace(temp, path)
        temp = None
        return results
    # Remove the staging file after a failure. Once replacement succeeds, temp
    # is cleared so cleanup does not touch the new output. Cleanup errors can
    # propagate; the caller currently reports enrichment errors as warnings.
    finally:
        if temp is not None:
            os.unlink(temp)
