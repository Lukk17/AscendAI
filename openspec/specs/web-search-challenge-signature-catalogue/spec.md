# web-search-challenge-signature-catalogue Specification

## Purpose
Defines what the catalogue of vendor markers and phrases contains, where each entry's provenance is recorded, how the
provenance sits in the one catalogue file the service loads, which languages the phrase supplement covers, and what evidence
a marker needs before it is admitted, so that the catalogue can be trusted, extended and corrected by reading it.

## Requirements

### Requirement: The runtime catalogue is one maintained file

The catalogue the service loads SHALL be one maintained file in the repository that holds the vendor markers, the
phrases and their provenance together. The service SHALL load that file directly, with no generated copy and no
generator beside it, and SHALL fail at startup with a message naming the file when the file is missing or malformed.

#### Scenario: The file the service loads is the file that is maintained

- **WHEN** a marker or a translation is added to the catalogue file
- **THEN** the service loads it at its next start with no other file changed

#### Scenario: A missing catalogue

- **WHEN** the catalogue file is missing or is not valid JSON
- **THEN** the service refuses to start and the message names the file

### Requirement: Every vendor marker carries a source and a verification date

Each vendor marker in the catalogue file SHALL record the signal it feeds, the URL of the source it was verified against and
the date of that verification. A marker without a source SHALL be rejected by the test suite. Markers that could not
be verified against a vendor page or a maintained detector SHALL NOT be in the catalogue and SHALL be listed in the
design as excluded.

#### Scenario: A marker without a source

- **WHEN** a marker is added to the catalogue file with no source URL
- **THEN** the test suite fails and names the marker

#### Scenario: The excluded list is honoured

- **WHEN** the catalogue is loaded
- **THEN** none of the markers the design lists as unverified is present

### Requirement: The catalogue covers the named vendors

The catalogue SHALL carry markers for Cloudflare managed and JavaScript challenges and the explicit Turnstile script,
DataDome, GeeTest, Akamai Bot Manager, Imperva Incapsula, Kasada, MTCaptcha, Friendly Captcha, Arkose Labs,
hCaptcha, Google reCAPTCHA, PerimeterX and HUMAN, DDoS-Guard, Amazon's own captcha page and AWS WAF. For each vendor
it SHALL record at least one marker in the vendor signature family.

#### Scenario: Every named vendor is present

- **WHEN** the catalogue is loaded
- **THEN** each named vendor has at least one marker

#### Scenario: Definitive markers are documented as such

- **WHEN** a marker is recorded as definitive
- **THEN** its source is the vendor's own documentation of that header

### Requirement: Every marker is admitted with a fixture that fires it

Every vendor script, interstitial structure and definitive header marker SHALL be fired by at least one fixture in
the corpus. Every vendor SHALL have at least one wall fixture. A marker with no fixture SHALL fail the test suite.

#### Scenario: A marker with no fixture

- **WHEN** a marker is added to the catalogue file and no fixture fires it
- **THEN** the corpus test fails and names the marker

#### Scenario: A fixture removed from under a marker

- **WHEN** the only fixture firing a marker is removed
- **THEN** the corpus test fails and names the marker

### Requirement: Phrases are a supplement with stable ids, captured per language, never typed

The phrase table SHALL hold sixteen phrase ids, each with a canonical English text and a translation per language only
where one has been captured. Each translation SHALL record the URL it was captured from, the tier or the browser locale
it was captured through, and the date. A translation with no capture record SHALL be rejected by the test suite.

#### Scenario: A translation without provenance

- **WHEN** a translation is added to the catalogue file with no capture record
- **THEN** the test suite fails and names the phrase and the language

#### Scenario: Every phrase the old dictionary carried is present

- **WHEN** the catalogue is loaded
- **THEN** every phrase the previous dictionary carried, in English and in Polish, is present under its id

### Requirement: The phrase table covers thirty languages

The language set SHALL be thirty BCP 47 codes: the official languages of the European Union except Irish and Maltese,
plus Ukrainian, Russian, Turkish, Japanese, Korean, Simplified Chinese, Traditional Chinese and Arabic.

#### Scenario: Coverage is visible

- **WHEN** the catalogue test runs
- **THEN** it prints a table with one column per language code and one row per phrase id, marking each captured
  translation

### Requirement: Phrases are normalised once, by one function

Phrases SHALL be normalised when the catalogue is loaded and at match time by the same function: Unicode
compatibility normalisation, case folding, punctuation removal and whitespace collapsing. The loader SHALL call that
function from the matcher rather than defining its own.

#### Scenario: Ellipsis variants match

- **WHEN** a page title is `Just a moment…` with a single ellipsis character
- **THEN** the phrase `Just a moment...` matches

#### Scenario: One implementation

- **WHEN** the catalogue loader is inspected
- **THEN** it defines no normalisation function of its own

### Requirement: The corpus holds real captures, marked synthetic only when no public page exists

Each fixture SHALL record its source URL, capture date, capture method, status, the allowlisted headers, the cookie
names, and its expected verdict, intervention type, vendor and the signals that must and must not fire. A fixture SHALL
be marked synthetic only when no public page served that vendor's wall at capture time, SHALL then be built from cited
markers alone, and SHALL be replaced by a real capture when one is observed.

#### Scenario: A synthetic fixture beside a real one

- **WHEN** a real capture is added for a vendor that has a synthetic fixture
- **THEN** the synthetic fixture is removed in the same change
- **AND** the corpus test rejects a manifest that carries both

### Requirement: No fixture is large or carries a secret or personal data

No fixture SHALL exceed 200 kilobytes, and no fixture SHALL contain a cookie value, a session token or personal data.

#### Scenario: A fixture over the size bound

- **WHEN** a fixture larger than 200 kilobytes is added
- **THEN** the corpus test fails and names it

#### Scenario: A fixture carrying a cookie value

- **WHEN** a fixture contains a catalogued cookie name followed by a value
- **THEN** the corpus test fails and names it

### Requirement: The corpus pins both sides of the threshold

The corpus SHALL contain, beside the wall fixtures, a counterexample set including a blog post with a captcha under its
comment form, a page hosting a challenge widget beside its own short text, a vendor's own page hosting its widget beside
real content, a login page with a captcha, articles in at least five languages including two in non-Latin scripts, a 404
page, a 403 with a large real body, and a script-only application shell.

#### Scenario: The counterexample set sits beside the wall fixtures

- **WHEN** the corpus is listed
- **THEN** it holds a counterexample set beside the wall fixtures
- **AND** that set includes a 404 page, a 403 with a large real body and a script-only application shell

### Requirement: The corpus test asserts the verdict of every fixture

The corpus test SHALL run every fixture through the scoring function and assert its expected verdict.

#### Scenario: Every fixture has the expected verdict

- **WHEN** the corpus test runs
- **THEN** every wall fixture is judged a wall with its expected type and vendor
- **AND** every counterexample is judged as its manifest states

#### Scenario: Near misses are visible

- **WHEN** the corpus test runs
- **THEN** it prints each fixture's score and margin to the threshold
- **AND** fixtures within twenty points of the threshold are listed under their own heading

### Requirement: A fake-site page holds the large 403 counterexample until a real one is captured

Until a public article served with 403 is captured, the 403 with a large real body SHALL be held by the e2e fake-site
page `rich-403.html` through its verdict test, and the gap SHALL be listed with the probed addresses under "Known gaps"
in the corpus README. A captured block page SHALL never be filed as that counterexample.

#### Scenario: A large 403 block page is a wall

- **WHEN** a 403 page larger than `CHALLENGE_WALL_MAX_BYTES` carries a catalogue body phrase behind inline styles
  and inline images, such as Reddit's "You've been blocked by network security" page
- **THEN** the verdict is a wall with `status_large_body` and `phrase_body` fired
- **AND** an article that only quotes the phrase stays content
