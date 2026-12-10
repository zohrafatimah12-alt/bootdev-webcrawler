"""Where public visitors may send requests to the Gemini API free tier.

Source: Google's "Available regions" page
(https://aistudio.google.com/docs/available-regions, read 2026-12-10) and the
Gemini API Additional Terms (effective 2026-03-23), which allow only Paid
Services for API clients offered to users in the European Economic Area,
Switzerland or the United Kingdom. Recheck both before changing this list.

Codes are ISO 3166-1 alpha-2 (XK for Kosovo), as Vercel reports them in
x-vercel-ip-country. A country not listed here, or an unknown country, gets no
AI requests (the check fails closed). A location header is an estimate, not
proof of where someone is.
"""

# Listed by Google as available.
AVAILABLE = frozenset("""
AL DZ AS AD AO AI AQ AG AR AM AW AU AT AZ BS BH BD BB BE BZ BJ BM BT BO BA BW BR
IO VG BN BG BF BI CV KH CM CA BQ KY CF TD CL CX CC CO KM CK CR CI HR CW CZ CD DK
DJ DM DO EC EG SV GQ ER EE SZ ET FK FO FJ FI FR GF GA GM GE DE GH GI GR GL GD GU
GT GG GN GW GY HT HM HN HU IS IN ID IQ IE IM IL IT JM JP JE JO KZ KE KI XK KW KG
LA LV LB LS LR LY LI LT LU MG MW MY MV ML MT MH MR MU MX FM MD MC MN ME MS MA MZ
NA NR NP NL NC NZ NI NE NG NU NF MK MP NO OM PK PW PS PA PG PY PE PH PN PL PT PR
QA CY CG RO RW RE BL SH KN LC PM VC WS SM ST SA SN RS SC SL SG SK SI SB SO ZA GS
KR SS ES LK SD SR SE CH SY TW TJ TZ TH TL TG TK TO TT TN TM TC TV TR UG UA AE GB
US UM UY VI UZ VU VA VE VN WF EH YE ZM ZW AX
""".split())

# Free tier not allowed: EU member states (including outermost regions such as
# French Guiana, Réunion and Åland), Iceland, Liechtenstein, Norway (EEA),
# Switzerland and the United Kingdom.
PAID_ONLY = frozenset("""
AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE
GF RE AX GP MQ YT MF IS LI NO CH GB
""".split())

FREE_TIER_COUNTRIES = AVAILABLE - PAID_ONLY


def ai_allowed(country: str) -> bool:
    return country.strip().upper() in FREE_TIER_COUNTRIES
