# Sample incidents

Paste these into the **Incident Input** node (one at a time) and click **Execute workflow**.
The first one is already filled in when you import the workflow. The same data is in
`incidents.json`, which the tests use. All names, email addresses, phone numbers, card numbers
and keys here are fictional test values (the card is the standard 4111... test number).

| # | What it shows | Expected severity · urgency | Expected team |
|---|---|---|---|
| 1 | Payments problem with personal data pasted in (masking) | HIGH · ONGOING | Payments backend |
| 2 | Search broken for a moderate number of customers | MEDIUM · NEW | Catalog and search |
| 3 | Minor problem, few customers | LOW · ONGOING | Catalog and search |
| 4 | Few customers but login is business-critical (raised one level) | MEDIUM · NEW | Accounts and login |
| 5 | Whole site down for over an hour | HIGH · PROLONGED | Platform and site reliability |

## 1. Payments, high severity, ongoing (the default input)

- **error_summary:** Lots of customers are calling to say checkout fails when they pay by card. One customer, priya.sharma@example.com (+44 7700 900123), says her card 4111 1111 1111 1111 was charged twice for order 784512339.
- **specific_error:** Payment failed (code PAY-502). Please try again. Ref: sk_live_FAKEdemo00KEY
- **users_affected:** around 120 customers in the last half hour
- **minutes_since_start:** 35

What the agent sees after redaction: *"...One customer, [EMAIL] ([PHONE]), says her card [CARD] was charged twice for order [NUMBER]."*
and *"...Ref: [SECRET]"*. The error code `PAY-502` stays readable.

## 2. Search, medium severity, new

- **error_summary:** Customers say the search bar shows no results for anything, even simple words like 'shoes'. Browsing the categories still works.
- **specific_error:** No results found
- **users_affected:** about 40 so far
- **minutes_since_start:** 10

## 3. Wrong product photos, low severity, ongoing

- **error_summary:** A few customers say the product photos on the Garden page show the wrong items, e.g. a lawn mower picture on a plant pot.
- **specific_error:** *(leave empty)*
- **users_affected:** 3 customers
- **minutes_since_start:** 25

## 4. Password reset, medium severity (raised from low), new

- **error_summary:** Two customers say they can't log in because the password reset email never arrives. One left a call-back number: (415) 555-0134.
- **specific_error:** We couldn't send the reset link. Try again later.
- **users_affected:** 2 customers
- **minutes_since_start:** 5

## 5. Whole site down, high severity, prolonged

- **error_summary:** The whole website is down: customers get an error page on every page, and the app won't load either. Social media is full of complaints.
- **specific_error:** 502 Bad Gateway
- **users_affected:** everyone, it seems
- **minutes_since_start:** 75
