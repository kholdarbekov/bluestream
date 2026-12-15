"""The company's postal address on one line (owner decision 39): built from the structured address parts on the
Settings page (group company, section address), so the address is edited in one place.

The footer of every customer email prints it. The website's structured data publishes the same parts separately
(`inject_global_vars`, business_app/frontend/routes.py).
"""

from typing import Mapping

from babel import Locale


def company_address_line(config: Mapping) -> str:
    """The line as "<street>, <city>, <postal code>, <country>": each part only when set; the country is the English
    name of COMPANY_COUNTRY_CODE (the code itself when Babel does not know it). The region is left out: the city
    already names where the office is. `config` is `current_app.config` (it serves the Settings overrides) or a config
    class's own values outside Flask."""
    code = config["COMPANY_COUNTRY_CODE"]
    country = Locale("en").territories.get(code, code) if code else ""
    parts = (config["COMPANY_STREET_ADDRESS"], config["COMPANY_CITY"], config["COMPANY_POSTAL_CODE"], country)
    return ", ".join(part.strip() for part in parts if part and part.strip())
