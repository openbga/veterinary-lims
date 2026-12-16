# Accounting CSV

On **Invoices**, choose **Export accounting CSV**. Enter the first and last issue dates,
choose **Check period**, then **Download CSV**. Both dates count. The file uses the dates
printed on the issued documents and covers all payers. Each credit note belongs to the
period of its own issue date.

Use the column names below to map the CSV into your accounting system. The file uses UTF-8
with a byte order mark, comma delimiters, CRLF line endings and one header row. A period
without issued documents has just the header. Each document is grouped in the file.
Documents are ordered by issue date, issue time and stored document ID. Lines are ordered
by their position on the document.

| Column | Value |
| --- | --- |
| `document_number` | Issued number, for example `INV-000123` or `CN-000014` |
| `document_type` | `invoice` or `credit` |
| `issue_date` | The document's recorded laboratory issue date, as `YYYY-MM-DD` |
| `payer_id` | Stable local identifier for the bill-to organization |
| `payer_name` | Organization name as issued |
| `payer_account_code` | Account code as issued, blank if the payer had no code |
| `currency` | Laboratory currency on the document, for example `USD` |
| `original_invoice_number` | The invoice number a credit note applies to, blank on invoice rows |
| `line_position` | The line number on this document, starting at 1 |
| `original_line_position` | The invoice line a credit note line applies to, blank on invoice rows |
| `charge_id` | Stable local identifier for the source charge, shared by its invoice and credit note rows |
| `accession_number` | Accession number copied onto the issued line |
| `charge_date` | Laboratory charge date on the issued line, as `YYYY-MM-DD` |
| `ready_date` | Laboratory readiness date on the issued line, as `YYYY-MM-DD` |
| `charge_type` | Source type, for example `test`, `panel`, `manual` or `credit` |
| `description` | Description as issued |
| `line_amount` | Signed decimal with two places, a decimal point and no thousands separator. Credit note lines and manual credits are negative |

Import account codes and accession numbers as text to retain leading zeros. A protective
apostrophe precedes text that could be interpreted as a spreadsheet formula. Normal
numeric amounts retain their signs.

The download uses a fresh reading of the issued documents. A document that is still
being issued at that point can appear in a later export. Repeating a period can therefore
include previous rows. The document number and line position identify each row.
