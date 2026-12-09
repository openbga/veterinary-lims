# Third-party software

OpenBGA Veterinary LIMS is AGPL-3.0-only (copyright and trademark notice: [NOTICE](NOTICE)). Third-party packages retain their own licenses and notices.
The root LICENSE is the unmodified text retrieved from <https://www.gnu.org/licenses/agpl-3.0.txt>.
`uv.lock` identifies the exact Python distributions; installed distributions retain their license
files in the image. Do not strip those files or the notices in bundled browser assets.

| Component | Upstream license / source |
| --- | --- |
| Django | BSD-3-Clause; https://github.com/django/django/blob/main/LICENSE |
| django-allauth | MIT; https://github.com/pennersr/django-allauth/blob/main/LICENSE |
| fido2 (via django-allauth[mfa]) | BSD-2-Clause OR Apache-2.0 OR MPL-2.0 (Yubico); retain COPYING, COPYING.APLv2, COPYING.MPLv2 |
| qrcode (via django-allauth[mfa]) | BSD-3-Clause (Lincoln Loop), including code under the MIT license (Kazuhiko Arase); "QR Code" is a registered trademark of DENSO WAVE INCORPORATED |
| cryptography | Apache-2.0 OR BSD-3-Clause; retain LICENSE, LICENSE.APACHE, LICENSE.BSD (wheels bundle OpenSSL, Apache-2.0) |
| Psycopg / psycopg-binary | LGPL-3.0-only; https://github.com/psycopg/psycopg/blob/master/LICENSE.txt |
| Gunicorn | MIT; https://github.com/benoitc/gunicorn/blob/master/LICENSE |
| WhiteNoise | MIT; https://github.com/evansd/whitenoise/blob/main/LICENSE |
| Pillow | MIT-CMU; wheels bundle third-party libraries whose notices are in the installed LICENSE file |
| dj-database-url | BSD-3-Clause; https://github.com/jazzband/dj-database-url/blob/master/LICENSE |
| Authlib | BSD-3-Clause; https://github.com/authlib/authlib/blob/main/LICENSE |
| joserfc (installed with Authlib) | BSD-3-Clause; https://github.com/authlib/joserfc/blob/main/LICENSE |
| Requests | Apache-2.0; https://github.com/psf/requests/blob/main/LICENSE |
| Installed with Requests: urllib3, idna, charset-normalizer, certifi | urllib3 MIT (https://github.com/urllib3/urllib3/blob/main/LICENSE.txt); idna BSD-3-Clause (https://github.com/kjd/idna/blob/master/LICENSE.md); charset-normalizer MIT (https://github.com/jawah/charset_normalizer/blob/master/LICENSE); certifi MPL-2.0 (https://github.com/certifi/python-certifi/blob/master/LICENSE) |
| ReportLab (label PDFs) | BSD-3-Clause; https://hg.reportlab.com/hg-public/reportlab/file/tip/LICENSE.txt |
| Fonts in the ReportLab wheel (`reportlab/fonts`; the labels never use them: they embed DejaVu Sans Condensed) | Each file with a notice of its own, by family, and where the notice is: Bitstream Vera 1.10 (`Vera.ttf`, `VeraBd.ttf`, `VeraIt.ttf`, `VeraBI.ttf`) under the Bitstream Vera Fonts licence, in `bitstream-vera-license.txt`; Dark Garden (`DarkGardenMK.pfb`, `DarkGardenMK.afm`, source `DarkGarden.sfd`), Copyright Michal Kosmulski, GPL-2.0-or-later with a font embedding exception, in `DarkGarden-copying.txt` and `DarkGarden-copying-gpl.txt`; CALLIG15 (`callig15.pfb`, `callig15.afm`), Copyright 1992 Peter Vanroose, 1999 S. Dachian, with its terms of use in the header of `callig15.pfb`; Arial MT (`_a______`, `_ab_____`, `_ai_____`, `_abi____`) and Times New Roman PS (`_er_____`, `_eb_____`, `_ei_____`, `_ebi____`), Copyright The Monotype Corporation; Courier (`com_____`, `cob_____`, `coo_____`, `cobo____`), Symbol (`sy______`), ITC Zapf Dingbats (`zd______`; a registered trademark of International Typeface Corporation), Adobe Sans MM (`zx______`) and Adobe Serif MM (`zy______`), Copyright Adobe Systems Incorporated. For the Type 1 files the notice is the `Notice` line of the metrics (`.afm`) and the header of the outline (`.pfb`), each `.pfb` beside its `.afm`; `hb-test.ttf` (a test font) carries no notice. Retain the directory and its notices as installed |
| charset-normalizer (via ReportLab) | MIT; https://github.com/jawah/charset_normalizer/blob/master/LICENSE |
| segno (label QR codes) | BSD-3-Clause; https://github.com/heuer/segno/blob/master/LICENSE; "QR Code" is a registered trademark of DENSO WAVE INCORPORATED |
| python-barcode (label Code 128 barcodes) | MIT; https://github.com/WhyNotHugo/python-barcode/blob/main/LICENCE |
| DejaVu Sans Condensed 2.37, regular and bold (the label font, labels/fonts) | Bitstream Vera Fonts licence, with DejaVu changes in the public domain and Arev glyphs under the Arev licence; https://github.com/dejavu-fonts/dejavu-fonts; retain labels/fonts/LICENSE |
| Bootstrap 5.3.8 | MIT; https://github.com/twbs/bootstrap/blob/v5.3.8/LICENSE; retain bundled license header/file under static/vendor/bootstrap-5.3.8/ |
| Popper (bundled in the Bootstrap JavaScript) | MIT. [Popper license and copyright](static/vendor/bootstrap-5.3.8/popper.LICENSE) |
| Bootstrap Icons 1.13.2 (subset in static/img/icons.svg, symbols copied verbatim) | MIT; https://github.com/twbs/icons/blob/v1.13.2/LICENSE; retain static/img/icons.LICENSE |
| Overpass (variable, latin and latin-ext subsets, via @fontsource-variable/overpass 5.3.0) | SIL Open Font License 1.1; Copyright 2021 The Overpass Project Authors (https://github.com/RedHatOfficial/Overpass); retain static/vendor/overpass-5.3.0/OFL.txt |
| HTMX 2.0.11 | 0BSD; https://github.com/bigskysoftware/htmx/blob/v2.0.11/LICENSE; retain bundled LICENSE under static/vendor/htmx-2.0.11/ |
| Tom Select 2.7.0 (including Sifter, Unicode Variants and microplugin) | Apache-2.0; https://github.com/orchidjs/tom-select/blob/v2.7.0/LICENSE; retain bundled license and headers under static/vendor/tom-select/ |
| Vanilla Calendar Pro 3.4.0 | MIT; https://github.com/uvarov-frontend/vanilla-calendar-pro/blob/v3.4.0/LICENSE; retain bundled LICENSE and the header under static/vendor/vanilla-calendar-pro-3.4.0/ |
| DataTables 3.1.5 / ColReorder 3.1.2 (with Bootstrap 5 integrations) | MIT; https://datatables.net/license/mit; retain bundled License.txt under static/vendor/datatables/ |
| Playwright / pytest-playwright (optional test tools) | Apache-2.0; https://github.com/microsoft/playwright-python/blob/main/LICENSE |
| zxing-cpp and pypdfium2 (test tools: decoding the labels' codes, reading their PDFs) | Apache-2.0 (zxing-cpp); BSD-3-Clause and Apache-2.0, bundling PDFium (pypdfium2) |

The container image is built on `python:3.14.10-slim-bookworm` (Debian 12) plus the `uv` binary
from `ghcr.io/astral-sh/uv`. The base image keeps the licences and notices recorded under
`/usr/share/doc/<package>/copyright`; Debian publishes the corresponding source for its packages.
Python wheels for Linux bundle native libraries whose notices ship in each package's metadata.
A redistributed binary/container release must include applicable corresponding
source and relinking materials required by its copyleft dependencies. Check the license files in the image when redistributing it.
