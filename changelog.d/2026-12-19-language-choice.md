---
date: 2026-12-19
type: added
impact: medium
title: Choose the language of your own interface
area: Accounts
link: account-language
---
**Language** in the account menu sets the language of your own menus and pages: English,
简体中文 (Simplified Chinese), हिन्दी (Hindi), Español, العربية (Arabic), Français, বাংলা (Bengali),
Português, Bahasa Indonesia or اردو (Urdu). The choice is kept with your account, so it follows you
to any workstation, and other people keep theirs. The application stays in English until you
choose.

So far the top bar, the navigation menu, the account and theme menus, the Help panel's controls, the
shared parts of forms, standard field error messages and the password and email pages are
translated; the rest of each page, its help and every record stay in English. In Arabic and Urdu the
page mirrors right to left, with the navigation menu on the right. Numbers keep their decimal point
and dates their order in every language.

## Technical notes

No migration: the choice is a presentation preference (key `language`). A new middleware,
`core.language.LanguageMiddleware`, follows authentication. Translations are kept in `locale/` with
their compiled `.mo` files, which the image carries. Bootstrap's right-to-left stylesheet from the
same 5.3.8 package is vendored beside the existing one. `FORMAT_MODULE_PATH` points at
`config/formats`, which keeps English's number and date formats for every language.
