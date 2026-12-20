"""Number and date formats while a person's language is active (settings.FORMAT_MODULE_PATH).

The chosen language changes words only (core.language): numbers keep the decimal point and dates
keep the patterns of English in every language, so a value reads, is typed and is read back by the
page's scripts the same way whoever looks at it. Each language's module takes English's formats;
Django's own per-language formats are not used. Month and weekday names are words, and follow
the language.
"""
