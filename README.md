# Labelwise prototype

Prototype API for packaged-food barcode lookup and portion calculations. Values are data from labels or Open Food Facts, not medical advice. It can read a barcode from an uploaded image. It also extracts reviewable text from label photos. It does not automatically convert extracted text into verified nutrition data or make a definitive health verdict. An optional AI question endpoint is described below.

## Run

If you already have the local `.venv-full` environment, start the API with `.\.venv-full\Scripts\python.exe -m uvicorn app.main:app --reload`. For a fresh checkout, install Python 3.11 or newer and run:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:OFF_USER_AGENT = "YourAppName/1.0 (your-contact@example.com)"
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/ for the mobile-friendly prototype, or http://127.0.0.1:8000/docs for interactive API documentation. On a phone, the backend must be reachable on the same network; browsers may require HTTPS for camera capture. The default database is SQLite (`nutrition.db`) for convenient local development. For PostgreSQL, create a database separately and set `DATABASE_URL` to a SQLAlchemy psycopg URL such as `postgresql+psycopg://user:password@localhost/nutrition`. The app creates its tables on startup; a deployed system needs proper schema migrations and backups.

- `GET /health` reports that the service is running.
- `GET /products/{barcode}` retrieves a cached product or imports it from Open Food Facts.
- `PUT /products/{barcode}` adds or replaces a product with label values. All nutrients are per 100 g or 100 ml; sodium is in mg. Specify `basis` as `g` or `ml`, and leave unknown values as null.
- `GET /products/{barcode}/portion?amount=40` scales available nutrients to a portion. If the basis is unknown, verify and update it first.

Open Food Facts data is crowdsourced and can be incomplete or stale. Confirm the exact variant and current label. Entries saved manually are unverified. Imports are cached without automatic refresh. Use `POST /products/{barcode}/refresh` to explicitly fetch a newer Open Food Facts record, or replace the record using the current label. Refresh refuses to overwrite manually entered label data and keeps the cached record when the upstream lookup fails. Open Food Facts database attribution and ODbL obligations apply; see https://world.openfoodfacts.org/terms-of-use. Set a real User-Agent with contact information and respect their API limits.

This is a local prototype: writes are unauthenticated. Do not expose it publicly until authentication, authorization, rate limiting, validation, privacy controls and a migration strategy are added. No personalized serving recommendations are implemented.

## Tests

```powershell
python -m pytest -q
```


`GET /products/{barcode}/assessment?amount=40` provides portion nutrients, protein per 100 kcal, and percentages of FSSAI average-adult labelling reference values for energy, added sugar, saturated fat and sodium. If the product includes a numeric serving size in its known unit, `amount` can be omitted. The endpoint does not assign a good/bad verdict or a personal serving recommendation. The percentages are not personal dietary targets; the source is linked in each response. This rule-based summary has not been reviewed by a dietitian.

`POST /scan/barcode` accepts a multipart file named `image`, decodes a single EAN-8, EAN-13 or UPC-A barcode, and looks up the product. Upload JPEG, PNG or WebP, up to 8 MiB and 20 megapixels. Images are processed in memory rather than saved. If no barcode is visible, the client must request another photo or let the user enter a barcode; front-of-pack OCR search is described below.


`POST /scan/label` accepts a label image in the same formats and limits and extracts raw text using a local OCR model. It does not save the image or automatically update a product. OCR is imperfect: review all text, especially allergen names, amounts and units, against the original label before manually saving data. Accuracy on Indian package labels and scripts has not yet been established; the bundled model should initially be treated as English-focused. It may take several seconds to load on first use.

`GET /products/search?q=...` searches locally saved product names and brands and Open Food Facts Search-a-licious. It returns candidates, not verified matches. If remote search is unavailable it still returns local results and sets `remote_search_available` to false. Search terms are sent to Open Food Facts.

`POST /scan/front` extracts text from a front-of-pack photo and searches using its longest detected line. OCR and this simple heuristic can choose slogans or misread names. It sends the extracted search text to Open Food Facts, not the photo; it does not save a product or select a result automatically. Confirm the exact brand, flavour, size and current label, or search again with corrected text. India-specific coverage has not been measured. The search API may return products sold outside India.

## Optional AI questions

`POST /products/{barcode}/questions` accepts JSON such as `{"question":"How much protein is in this serving?", "amount":40}`. `amount` is optional and uses the product's known g or ml basis. It sends the question and product context to OpenAI; the image itself is not sent. The backend includes available nutrients and, if requested, portion calculations. The response returns the product context so the client can display its source and missing information. It does not retain chat history in this app.

This feature is disabled until both `OPENAI_API_KEY` and `OPENAI_MODEL` are set in the server's environment. Choose a model supported by your API account. API usage may incur charges separate from ChatGPT. Do not put the key in the mobile app or commit it to source control. Users should be told that their question and product information go to OpenAI before using this feature; avoid including personal health information. `store=false` is sent to the Responses API; consult OpenAI's current data controls for details. AI output can be incorrect and must not be used as a substitute for checking allergens or professional advice. The rest of the app works without these settings.

See https://developers.openai.com/api/docs/quickstart and https://developers.openai.com/api/docs/guides/your-data.

`POST /scan/label/draft` takes JSON `{"text":"..."}` containing reviewed or OCR-extracted label text and returns suggested fields and the source line for each. It only suggests nutrient numbers when the text explicitly identifies one per-100-g or per-100-ml basis and no per-serving column; ambiguous rows, conflicting numbers, percentages and unsupported units are skipped. It does not save anything. This is a basic English-text parser, not a reliable nutrition-table reader; visually verify all fields, allergens and units before submitting a complete product through `PUT /products/{barcode}`.


`GET /compare?first=BARCODE1&second=BARCODE2&amount=100` compares equal amounts, 100 by default, when both products use the same known g or ml basis. It returns both assessments and first-minus-second differences; unknown values remain unknown. Equal amounts are not necessarily equal serving sizes, and the endpoint does not automatically label a product better.

**Imported nutrition basis:** Open Food Facts imports are returned with `basis: "unknown"` until the current label is checked and the product is saved with a confirmed basis. Package size alone cannot establish the basis of the nutrient values. Portion, assessment and comparison endpoints require a confirmed basis. Nutrients with Open Food Facts approximate or inequality modifiers are treated as unknown rather than exact values on new imports; older cached entries should be refreshed or replaced from the current label. Check all other source data as well.

`POST /products/{barcode}/confirm-label` lets a user retain an imported record after comparing the exact product and **all displayed nutrient values and ingredients** with the current package. Send `{"basis":"g", "serving_size":40, "exact_product_and_values_match_label":true, "expected_updated_at":"COPY_UPDATED_AT_FROM_PRODUCT_RESPONSE"}` (or `"ml"`; `serving_size` is optional). Use the exact `updated_at` returned in the product response you reviewed. Confirmation is rejected if the product changed since then. This records a user attestation; it does not independently verify the label. If any displayed field differs, update the product from the label using `PUT` instead. Unknown fields remain unknown. The original source URL is retained, and automatic refresh cannot overwrite the confirmed record.



