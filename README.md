# GheymatYar / Pioneers Price Updater

Local tool for updating **نرخ فروش اصلی** (main sale price) in Pioneers accounting
Excel exports from supplier PDF price lists.

- **Backend:** Python + FastAPI — multi-supplier-ready workflow
- **Frontend:** React + Vite — Persian RTL four-step wizard
- **Persistence:** SQLite for suppliers, confirmed name mappings, ignored products, settings
- **Delivery:** Same-origin localhost app; Windows packaging scripts included

## Repository layout

```
backend/     FastAPI app (src/gheymatyar)
frontend/    React + Vite UI
fixtures/    Anonymized / sample Excel + supplier PDF
docs/        Supplier guide + Windows packaging
scripts/     Dev helpers / launcher
installer/   PyInstaller + Inno Setup (build on Windows)
```

## Prerequisites (macOS development)

- **Python 3.11 or 3.12** (Homebrew `python@3.12` recommended; Windows packaging pins 3.12)
- Node.js `^20.19.0 || >=22.12.0`

## Backend

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -e ".[dev]"
uvicorn gheymatyar.main:app --reload --host 127.0.0.1 --port 8765
```

Health: [http://127.0.0.1:8765/api/health](http://127.0.0.1:8765/api/health)

Interactive OpenAPI docs are **disabled by default** (offline / no CDN). Enable with
`GHEYMATYAR_ENABLE_DOCS=1` if needed during development.

SQLite defaults to `~/.gheymatyar/gheymatyar.db` (override with `GHEYMATYAR_DATABASE_URL`
or `GHEYMATYAR_DATA_DIR`).

### Tests

```bash
cd backend && source .venv/bin/activate && pytest
```

## Frontend

```bash
cd frontend
npm install
npm run dev
```

Dev UI: [http://127.0.0.1:4567](http://127.0.0.1:4567) — Vite proxies `/api` to port `8765`.

```bash
npm run typecheck
npm test
npm run build
```

## Production (same origin)

1. `cd frontend && npm run build`
2. Start backend (serves `frontend/dist` automatically when present):

```bash
cd backend && source .venv/bin/activate
python -m gheymatyar
```

Opens [http://127.0.0.1:8765/](http://127.0.0.1:8765/). Override static root with
`GHEYMATYAR_STATIC_DIR`. Bind host remains `127.0.0.1`.

### Offline Windows installer

See [docs/windows_packaging.md](docs/windows_packaging.md) for the full guide.

- **Artifact:** one `GheymatYarSetup.exe` (no Python/Node on the target PC)
- **Build:** Windows only — local `scripts/windows/build_installer.ps1` or GitHub Actions
  workflow **Windows Offline Installer** (`.github/workflows/windows-installer.yml`)
- **Download from CI:** Actions → workflow run → Artifacts → **`GheymatYarSetup`**
- **Data:** mappings and ignored products survive upgrades in `%USERPROFILE%\.gheymatyar\`

macOS cannot produce the Windows EXE; use the Actions artifact or a Windows build host.

### Supplier support

Only `نرخ فروش اصلی` is written, and only on rows the user has explicitly approved when the new price is numerically different. The export lists only those products, not the rest of the uploaded catalog. That column is always **Rial**; there is no currency or price-basis setting. The only settings are the two warning thresholds, `price_increase_warning_percent` (default 30, seeded from the old `suspicious_percent_threshold`) and `price_decrease_warning_percent` (default 10). A change up to either threshold is approved automatically; a larger increase or decrease needs explicit approval. Saving them re-checks the open session at once, without re-uploading or re-matching. Amounts use `Decimal` — never float. Carton, length, branch, roll, and package quantities are never multiplied into the sale price, and VAT is not invented. A per-metre price is never written onto a branch unit such as `شاخه 6 متری`. Genuine extraction, duplicate-name, identity, and ambiguous-column blockers remain. The default download is a genuine Excel 97–2003 workbook (`.xls`, BIFF8 in an OLE2 container, `application/vnd.ms-excel`), written with `xlwt`. It is not HTML and not a renamed `.xlsx`; Pioneers imports this format and updates prices from the product code and main sale price. No Excel or Office is needed on the target PC. The sheet has exactly three columns: `کد کالا` (text, leading zeros kept), `نام کالا` (the exact name from the uploaded file), and `نرخ فروش اصلی` (the approved Rial price, as a number). It has one row per approved, changed product. The full 40-column `.xlsx` it is checked against stays available with `?format=xlsx`. Import into the Pioneers desktop application is still the final check.

| Key | List | Price handling |
|---|---|---|
| `azin_pipe` | آذین لوله | Printed Rial, 10% VAT included. Direct replacement. |
| `top_industrial` | گروه صنعتی تاپ | Printed Toman → Rial with `× 10` (e.g. 3,240,000 Toman → 32,400,000 Rial). Carton qty not multiplied. |
| `dina_polymer` | دینا پلیمر | Printed Rial. Pipe/drip prices stay per meter; fittings per piece. Fitting `#N/A` column is the price; drip table uses labeled `قیمت` (not adjacent `#N/A`). |
| `newpipe` | نیوپایپ | Pipe/fitting list and the two-page accessories list (ملزومات, recognized by its title plus «نیوباکس»). Printed Rial, 10% VAT included. Package length and box/carton counts are not multiplied. Same name with different prices is blocked. |
| `abrahan_pipe` | آبراهان | Printed cash Rial. `موجود` rows are skipped. VAT is not stated. |
| `kian` | کیان | Printed Toman → Rial with a single `× 10`. Package quantity is not multiplied. |
| `kaveh_gostar` | کاوه گستر | Printed Rial from the 7-page text list. Columns are found by header; pack and bolt counts are not multiplied. «*» cells are skipped. |
| `iranian_fittings` | اتصالات ایرانی | Printed cash Rial, one-page matrix (product × inch size). Reducer rows give row × column sizes. |
| `zaco_foreign_fittings` | اتصالات زاکو و خارجی | Printed cash Rial, one-page matrix plus mixed rows and the «اتصالات سیاه» section. Names keep the list's «زاکو و خارجی». |
| `sahargas` | سحرگاز | Printed Rial, five tables on one page. Each priced construction (مانیسمان, درزدار سنگین/استاندارد, سبک, …) is its own product. Sizes come from the size code column. PCS is not multiplied; «توافقی» and zero cells are skipped. |
| `texa` | صنایع شیرسازی تکسا | Printed Rial with «/» thousands (10/970/000). Codes repeat across products, so names identify products; spare parts on page 3 have no code. Dashed prices are skipped; carton count and weight are not multiplied. |
| `parvaz` | پرواز | Printed Rial with «/» thousands. No brand text in the list: detection only suggests it from the table layout (LOW) and the user must confirm. Carton count not multiplied. |
| `maziran_bast` | مازیران بست | Printed Rial. The eco clamp's two nut rows (8 and 8/10) are two products, «مهره M8» and «مهره M8/M10». «طبق سفارش» rows are skipped. |
| `sitco` | سیتکو | Printed Rial, one-page SCH40 matrix. Layout-only detection (LOW) with confirmation. Zero and «تماس بگیرید» prices are skipped. |
| `apafix` | آپافیکس | Printed Rial. The M8 and M8/M10 price columns are two products under the same 8-digit code (leading zeros kept). The U-bolt page gives one product per rod column. «استعلام» rows are skipped; carton count is never read as a price. |
| `mahak` | محک | Printed Toman → Rial with a single `× 10` (850 BB: 7,000,000 Toman → 70,000,000 Rial). Names end with the full code (e.g. «کد 850 BB»), so rows that print the same description stay separate. Carton qty not multiplied; «-» prices are skipped. |
| `polymer_golpayegan` | پلیمر گلپایگان | PG 234, 22 scanned pages converted by Acrobat ClearScan. The text layer's Persian and prices are unusable, so prices are read from the vector digit glyph shapes (no OCR engine) and names come from a hand-checked code catalog (`pg_catalog.py`). A price is used only when every digit is read with confidence, it stands clear of other text, nothing of it is left in the scan, and the catalog size is read on the same row; anything else is skipped with its reason. Printed Rial is the sale price; VAT is not considered. Carton counts are not multiplied. |
| `perfect_faucets` | شیرآلات پرفکت | 23-page faucet list. One product per model, product type and finish: a heading such as «استیل مات \| شیری \| مشکی» gives three products at one price, and «طلا براق - مات» gives gold gloss and gold matte. «جمع ست» totals are never products; where a set's four parts are printed with their total they must add up to it, or the set is skipped. Malformed prices, cells without a column heading and dashes are skipped. The list prints no currency word; its prices are Rial (confirmed by the owner) and are used as printed. No brand text in the list: layout-only detection (LOW) with confirmation. |
| `manisman` | مانیسمان | Six-page Word list: sinks, cooktops, hoods and ovens, with tables side by side. Page 1 sinks have براق (glossy) and آبی (blue) price columns, each its own product. Names carry type, model, size (as printed, e.g. «50×100»), colour and options; codes are kept where printed on one line. Printed Rial as listed; the 10% VAT note is ignored. Zero and blank prices are skipped, as are three cooktop rows whose model letters print as empty boxes. No brand text in the list: layout-only detection (LOW) with confirmation. |
| `pars_plast` | پارس پلاست | **Website**, not PDF: fetched from the official parsplast.co price list only when the user presses «دریافت قیمت از سایت». All six categories are read. Prices are printed Rial, never ×10 and never × pack quantity. Rows marked «استعلام قیمت» or «به زودی» are excluded. Website codes repeat across products, so each product is identified by its full name (brand, product, family, size) and the code is kept only as reference. The page structure is validated before any price is accepted, and the fetched page is kept as the session snapshot. |

The scanned Kaveh Gostar list is **not supported**, and Pars Plast **PDFs** stay unsupported (its prices come from its website instead). Their pages are image-only. Offline Persian OCR is not bundled, and Windows offline OCR has not been verified, so a scanned Kaveh Gostar PDF is refused when it is confirmed. PG 234 (Polymer Golpayegan) is read without OCR; see the table above for what is and is not covered.

Windows onedir packaging and import of the updated workbook into the Pioneers desktop app are not verified from this macOS tree.

See [docs/adding_a_supplier.md](docs/adding_a_supplier.md).

## API endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Health check |
| `GET` | `/api/suppliers` | Supported suppliers |
| `GET` | `/api/suppliers/{key}/mappings` | List saved name mappings |
| `PUT` | `/api/suppliers/{key}/mappings/{id}` | Correct a mapping |
| `DELETE` | `/api/suppliers/{key}/mappings/{id}` | Remove a mapping |
| `GET` | `/api/mappings/export` | Download every saved mapping of every supplier as `gheymatyar-mappings-YYYY-MM-DD.json` |
| `POST` | `/api/mappings/import/preview` | Classify an exported file (new / identical / conflict / invalid); writes nothing |
| `POST` | `/api/mappings/import` | Insert new mappings and only the conflicts listed in `replace`, in one transaction |
| `GET` | `/api/settings` | Read settings |
| `PUT` | `/api/settings` | Update settings |
| `POST` | `/api/sessions` | Create processing session |
| `GET` | `/api/sessions/{id}` | Session summary |
| `POST` | `/api/sessions/{id}/pioneers-excel` | Upload/parse Pioneers Excel |
| `POST` | `/api/sessions/{id}/supplier-pdf/detect` | Upload PDF and detect supplier (no price parse) |
| `POST` | `/api/sessions/{id}/supplier-pdf/confirm` | Confirm supplier and parse prices |
| `POST` | `/api/sessions/{id}/supplier-pdf` | Upload/parse with explicit `supplier_key` (API confirmation) |
| `POST` | `/api/sessions/{id}/supplier-website` | Fetch a website supplier's price list (Pars Plast) on request; 502 with `kind` on network or page-structure failure |
| `POST` | `/api/sessions/{id}/match` | Run name matching + price preview |
| `GET` | `/api/sessions/{id}/candidates` | List candidates (`?status=` optional) |
| `GET` | `/api/sessions/{id}/preview` | Matched price-change preview |
| `GET` | `/api/sessions/{id}/pioneers-products/search?q=` | Search Pioneers products |
| `POST` | `/api/sessions/{id}/candidates/{cid}/confirm-mapping` | Manual match + save mapping |
| `POST` | `/api/sessions/{id}/candidates/{cid}/ignore` | Soft-delete (ignore) a supplier product |
| `POST` | `/api/sessions/{id}/candidates/{cid}/restore` | Restore an ignored supplier product |
| `POST` | `/api/sessions/{id}/candidates/{cid}/review` | `INCLUDE` / `EXCLUDE` / `APPROVE` |
| `POST` | `/api/sessions/{id}/export` | Generate updated Excel (Excel 97–2003 `.xls` and `.xlsx`) |
| `GET` | `/api/sessions/{id}/download` | Download the Excel 97–2003 `.xls`; `?format=xlsx` for the `.xlsx` |

## Safety rules

- Original Excel is never overwritten
- Only `نرخ فروش اصلی` is modified
- Fuzzy name matches are never auto-confirmed
- A saved mapping wins over an exact name and is stored per supplier variant (normalized name, supplier code, and unit). Mappings saved before variants were distinguished are kept, but they are not applied automatically: the original code and unit are unknown, so each variant must be confirmed. If the Pioneers product is missing or no longer unique, the row stays unmatched until the user maps it again. Export and download recheck saved decisions and do not update a product from an obsolete target or a deletion made in another session
- Saved mappings can be backed up and moved between computers from «نگاشت‌های ذخیره‌شده» (`خروجی نگاشت‌ها` / `ورود نگاشت‌ها`). The JSON file (`format: gheymatyar-mappings`, `schema_version: 1`) holds supplier keys, names, codes, units, and Pioneers names and codes; it never holds SQLite ids, row numbers, sessions, or paths. Import rebuilds each identity with the supplier's own name rules, previews counts, and writes only after confirmation, in one transaction. Identical mappings are skipped, so importing again is safe. A mapping that points elsewhere here is replaced only when the user ticks it and the imported Pioneers product is free; a Pioneers product held by another supplier product is never taken over. Imported mappings are checked against the uploaded Pioneers file on every match, like any saved mapping.
- A Pioneers product has at most one active supplier product per supplier. Confirming or editing a mapping onto a product another supplier product already holds is rejected immediately with HTTP 409 and a structured body naming the Pioneers code, name, and holder. The UI shows «این کالای پایونیرز … قبلاً به کالای … نگاشت شده است». When both sides have a code, codes are compared; otherwise normalized names are. Reconfirming the same target is not a conflict, remapping releases the old target, ignored products hold nothing, and other suppliers are never blocked. Automatic matching keeps one holder per product (session choice > saved mapping > exact name). Duplicates already in SQLite, or recreated by restoring an ignored product, are flagged on the matching and mappings pages and never deleted. Check and save run under one lock, so concurrent requests cannot both claim a product. Export still rejects conflicting prices for one product as a final check
- Deleting a product on the matching page is a persistent ignore for that supplier and product identity (normalized name, supplier code, and unit). It does not remove the PDF row or any Pioneers product, and ignored rows are excluded from price review and Excel export. A later list that changes the code or unit is a different product and does not reuse the decision. Decisions are never shared across suppliers
- Suspicious price changes require explicit `APPROVE`
- Supplier auto-detection is a suggestion only; prices are never parsed or matched until the user confirms the company
- Export is all-or-nothing validation before write
- Production bind host: `127.0.0.1`

## Verified vs manual

| Capability | Status |
|---|---|
| Full wizard against fixtures via API | Covered by backend + frontend tests |
| Same-origin SPA after `npm run build` | Implemented |
| Windows installer binary | Spec + Inno + Actions workflow; download `GheymatYarSetup` artifact |
| Import into Pioneers desktop app | **Manual** — tool only downloads Excel |
