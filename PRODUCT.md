# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

People who want personalized food understanding in everyday life: shoppers in store aisles, people checking products at home, and people managing diet or allergies. Confirmed primary audience is broad across those situations rather than a single scene.

## Product Purpose

BiteWise helps someone identify a packaged food product and receive an AI-assisted analysis tailored to their health, diet, and sustainability preferences. Success on `/upload` means the visitor can identify a product, express what matters about them, and submit for analysis without confusion.

Confirmed optimization for this surface: **depth** — rich personalization and thorough analysis before submit, not speed-first shortcuts.

## Positioning

Barcode/product lookup via Open Food Facts plus Claude-powered personalized analysis. Neighboring barcode apps can show generic nutrition; BiteWise’s claim is analysis conditioned on the visitor’s allergies, diet, clinical context, and eco priorities.

## Operating Context

Flask web app. Visitor identifies a product (photo of barcode, camera capture, manual barcode, or Open Food Facts name search), optionally fills a personalization profile, then POSTs to `/upload` for analysis and a results page.

## Capabilities and Constraints

Server accepts:

- Product identity: `photo` file and/or `manual-barcode` and/or `selected_barcode`
- Profile fields: `allergies`, `intolerances`, `dietary_style`, `dislikes`, `clinical_conditions`, `medications`, `activity_level`, `environmental_pref`, `eco_score_concern_level`

UI may regroup or redesign identification and personalization presentation. Fields the server already accepts should remain available so analysis depth is preserved. No requirement to copy the previous UI structure, layout, or visual language.

Stack is the existing Flask + Jinja + static CSS/JS project (not greenfield).

## Brand Commitments

Product name: **Bite Wise** (wordmark with a space on product UI). Compact “BiteWise” may still appear in technical/repo contexts. Leaf motif is not required on the scan Operate surface; typographic wordmark preferred there.

## Evidence on Hand

Runnable local app (`app.py`), templates (`upload.html`, `result.html`, `index.html`), Open Food Facts integration, Claude analysis path. No customer testimonials or press to invent.

## Product Principles

1. Depth over haste — personalization is first-class, not a buried afterthought.
2. Product identity is required; profile depth is encouraged but still skippable field-by-field.
3. Preserve backend contract while reinventing the interface.
4. Speak clearly about allergies and health without sensational UI.
5. One task path: identify → personalize → analyze.

## Accessibility & Inclusion

No product-specific standard locked yet; follow WCAG-minded contrast, labels, and keyboard-reachable controls on web.
