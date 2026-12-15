"""Settings group `company` (spec 2026-12-13 §8). See `shared/settings/registry.py` for how to add a def."""

from typing import List

from shared.settings.types import FLASK_CONFIG, SettingDef
from shared.settings.validators import (
    company_tin,
    country_code,
    ga4_measurement_id,
    geo_latitude,
    geo_longitude,
    instagram_url,
    opening_hours,
    optional_iso_date,
    optional_url,
    phone_number,
    postal_code,
    required_text,
    site_verification_token,
    telegram_bot_url,
    telegram_bot_username,
    telegram_channel_url,
    wikidata_id,
    yandex_metrica_id,
)


DEFS: List[SettingDef] = [
    SettingDef(
        key="COMPANY_NAME",
        group="company",
        section="identity",
        type="str",
        default=FLASK_CONFIG,
        label="Brand name",
        description="The name customers know the company by. Shown in website page titles and logo text, the site's "
        "structured data and product feeds, email subjects and footers, Telegram notices, and as the email sender "
        "name when no sender name is set. The footer copyright line does not use it.",
        services=("business_app", "celery_worker"),
        validate=required_text,
    ),
    SettingDef(
        key="COMPANY_LEGAL_NAME",
        group="company",
        section="identity",
        type="str",
        default=FLASK_CONFIG,
        label="Legal name",
        description="The company's registered legal name, published as legalName in the website's structured data "
        "for search engines and AI assistants. Leave empty to leave it out. The footer copyright line does not use it.",
        services=("business_app",),
    ),
    SettingDef(
        key="COMPANY_TIN",
        group="company",
        section="identity",
        type="str",
        default=FLASK_CONFIG,
        label="Company TIN (STIR)",
        description="The company's 9-digit taxpayer number. Sent on every Click receipt (fiscalization), used for the "
        "Tax Committee (Asl Belgisi) marking-code token, and shown in the token-failure alert.",
        services=("business_app", "celery_worker"),
        validate=company_tin,
        warning="A wrong TIN makes every Click receipt and every Tax Committee token check fail until it is corrected.",
    ),
    SettingDef(
        key="COMPANY_PHONE",
        group="company",
        section="contacts",
        type="str",
        default=FLASK_CONFIG,
        label="Company phone",
        description="The public phone number in the website header and footer, the site's structured data and "
        "transactional emails.",
        services=("business_app", "celery_worker"),
        validate=phone_number,
    ),
    SettingDef(
        key="COMPANY_EMAIL",
        group="company",
        section="contacts",
        type="email",
        default=FLASK_CONFIG,
        label="Company email",
        description="The public email address in the website footer and contact page, the site's structured data "
        "and the footer of every customer email.",
        services=("business_app", "celery_worker"),
    ),
    SettingDef(
        key="MAIL_SUPPORT_EMAIL",
        group="company",
        section="contacts",
        type="email",
        default=FLASK_CONFIG,
        label="Lab reports and documents email",
        description="Where the website tells visitors to ask for lab-test reports and, for businesses, contracts and "
        "quality documents: the filtration process, sources and quality standards pages, and the llms.txt summary "
        "AI assistants read.",
        services=("business_app",),
    ),
    SettingDef(
        key="BREVO_SENDER_EMAIL",
        group="company",
        section="contacts",
        type="email",
        default=FLASK_CONFIG,
        label="Email sender address",
        description="The From address of every email the system sends (through Brevo), such as email confirmation, "
        "password reset and order emails.",
        services=("business_app", "celery_worker"),
        warning="Brevo sends only from an address or domain verified in the Brevo account. Any other address makes "
        "every email fail until it is corrected.",
    ),
    SettingDef(
        key="BREVO_SENDER_NAME",
        group="company",
        section="contacts",
        type="str",
        default=FLASK_CONFIG,
        label="Email sender name",
        description="The sender name customers see next to the From address of every email. Leave empty to use the "
        "brand name.",
        services=("business_app", "celery_worker"),
    ),
    SettingDef(
        key="COMPANY_TELEGRAM_BOT_URL",
        group="company",
        section="links",
        type="url",
        default=FLASK_CONFIG,
        label="Customer Telegram bot link",
        description="The customer bot's link, https://t.me/ and the bot's username. Used by every \"Open the bot\" "
        "button on the website and in emails, the bot links in notices, the link that ties a website account to "
        "Telegram, and Payme's return link after paying. The contact page shows it as @username.",
        services=("business_app", "celery_worker"),
        validate=telegram_bot_url,
        warning="It must be the bot this system runs (the one the bot token belongs to). Another bot's link sends "
        "customers to a bot that does not know them, and linking a website account to Telegram stops working.",
    ),
    SettingDef(
        key="STAFF_BOT_USERNAME",
        group="company",
        section="links",
        type="str",
        default=lambda: "blue_stream_group_staff_bot",
        label="Staff Telegram bot username",
        description="The staff bot's username, without @ (such as blue_stream_group_staff_bot). The one-time invite "
        "links the Staff and Sales agents pages create for a new driver, operator or agent open this bot.",
        services=("business_app",),
        validate=telegram_bot_username,
        warning="It must be the staff bot this system runs (the one the staff bot token belongs to). Another bot's "
        "username makes every new invite link open a bot that cannot accept it.",
    ),
    SettingDef(
        key="COMPANY_TELEGRAM_CHANNEL_URL",
        group="company",
        section="links",
        type="url",
        default=lambda: "https://t.me/aqua_element_uz",
        label="Telegram channel link",
        description="The company's public Telegram channel, https://t.me/ and the channel's username. Linked in the "
        "website menu, footer, contact page and gallery, listed in the site's structured data and the public product "
        "and loyalty feeds, and shown on the contact page as @username.",
        services=("business_app",),
        validate=telegram_channel_url,
    ),
    SettingDef(
        key="COMPANY_INSTAGRAM_URL",
        group="company",
        section="links",
        type="url",
        default=lambda: "https://www.instagram.com/aqua_element.uz",
        label="Instagram link",
        description="The company's Instagram profile. Linked in the website menu, footer, contact page and "
        "gallery, listed in the site's structured data and the public product and loyalty feeds, and shown on the "
        "contact page as @username.",
        services=("business_app",),
        validate=instagram_url,
    ),
    # ── Identity in the website's structured data (search engines and AI assistants) ──
    SettingDef(
        key="COMPANY_FOUNDING_DATE",
        group="company",
        section="identity",
        type="str",
        default=FLASK_CONFIG,
        label="Founding date",
        description="The date the company was founded, written YYYY-MM-DD (such as 2025-04-16). Published as "
        "foundingDate in the website's structured data. Leave empty to leave it out.",
        services=("business_app",),
        validate=optional_iso_date,
    ),
    SettingDef(
        key="COMPANY_LOGO_URL",
        group="company",
        section="identity",
        type="str",
        default=FLASK_CONFIG,
        label="Logo image link",
        description="The full web address of the logo image search engines and AI assistants show for the company "
        "(the website's structured data). Leave empty to use the website's own logo.",
        services=("business_app",),
        validate=optional_url,
    ),
    # ── The office's address, map location and hours (the Store block of the structured data, the footer) ──
    SettingDef(
        key="COMPANY_STREET_ADDRESS",
        group="company",
        section="address",
        type="str",
        default=FLASK_CONFIG,
        label="Street and building",
        description="The office's street and building, published in the website's structured data, the Store "
        "block search engines show for local searches. With no street and no map location, that block is left "
        "out. Also the start of the address line in the footer of every customer email (street, city, postal "
        "code, country).",
        services=("business_app", "celery_worker"),
    ),
    SettingDef(
        key="COMPANY_CITY",
        group="company",
        section="address",
        type="str",
        default=FLASK_CONFIG,
        label="City",
        description="The office's city in the website's structured data and the address line in the footer of "
        "every customer email. Leave empty to leave it out.",
        services=("business_app", "celery_worker"),
    ),
    SettingDef(
        key="COMPANY_REGION",
        group="company",
        section="address",
        type="str",
        default=FLASK_CONFIG,
        label="Region",
        description="The office's region in the website's structured data. Leave empty to leave it out.",
        services=("business_app",),
    ),
    SettingDef(
        key="COMPANY_POSTAL_CODE",
        group="company",
        section="address",
        type="str",
        default=FLASK_CONFIG,
        label="Postal code",
        description="The office's 6-digit postal code in the website's structured data and the address line in "
        "the footer of every customer email. Leave empty to leave it out.",
        services=("business_app", "celery_worker"),
        validate=postal_code,
    ),
    SettingDef(
        key="COMPANY_COUNTRY_CODE",
        group="company",
        section="address",
        type="str",
        default=FLASK_CONFIG,
        label="Country code",
        description="The two-letter country code of the office's address (UZ for Uzbekistan), always published "
        "with the address in the website's structured data. The address line in the footer of every customer "
        "email ends with the country's English name.",
        services=("business_app", "celery_worker"),
        validate=country_code,
    ),
    SettingDef(
        key="COMPANY_GEO_LATITUDE",
        group="company",
        section="address",
        type="str",
        default=FLASK_CONFIG,
        label="Office latitude",
        description="The office's latitude in decimal degrees, such as 41.2995. Published with the longitude as the "
        "office's map location in the website's structured data. Set both or leave both empty. This is the "
        "office, not the warehouse drivers load at.",
        services=("business_app",),
        validate=geo_latitude,
        depends_on=("COMPANY_GEO_LONGITUDE",),
    ),
    SettingDef(
        key="COMPANY_GEO_LONGITUDE",
        group="company",
        section="address",
        type="str",
        default=FLASK_CONFIG,
        label="Office longitude",
        description="The office's longitude in decimal degrees, such as 69.2401. Published with the latitude as the "
        "office's map location in the website's structured data. Set both or leave both empty.",
        services=("business_app",),
        validate=geo_longitude,
        depends_on=("COMPANY_GEO_LATITUDE",),
    ),
    SettingDef(
        key="COMPANY_OPENING_HOURS",
        group="company",
        section="address",
        type="str",
        default=FLASK_CONFIG,
        label="Office hours",
        description="The office's working hours (not the delivery hours) as days and times, such as Mo-Sa "
        "09:00-18:00; several separated by commas, such as Mo-Fr 09:00-18:00, Sa 10:00-16:00. Days are Mo Tu We "
        "Th Fr Sa Su. The website footer and contact page print them in the visitor's language and the structured "
        "data publishes them. Leave empty to show no office hours.",
        services=("business_app",),
        validate=opening_hours,
    ),
    # ── The company's records on other sites (sameAs in the structured data and the public feeds) ──
    SettingDef(
        key="COMPANY_WIKIDATA_ID",
        group="company",
        section="links",
        type="str",
        default=FLASK_CONFIG,
        label="Wikidata item",
        description="The company's Wikidata item, Q and digits, such as Q139719296. Its link is listed in the "
        "website's structured data, the public product and loyalty feeds, the sources page and llms.txt. Leave "
        "empty to leave it out.",
        services=("business_app",),
        validate=wikidata_id,
    ),
    SettingDef(
        key="COMPANY_WIKIPEDIA_URL",
        group="company",
        section="links",
        type="str",
        default=FLASK_CONFIG,
        label="Wikipedia article link",
        description="The company's Wikipedia article. Listed in the website's structured data and the public "
        "product and loyalty feeds. Leave empty to leave it out.",
        services=("business_app",),
        validate=optional_url,
    ),
    SettingDef(
        key="COMPANY_FACEBOOK_URL",
        group="company",
        section="links",
        type="str",
        default=FLASK_CONFIG,
        label="Facebook page link",
        description="The company's Facebook page. Listed in the website's structured data and the public product "
        "and loyalty feeds. Leave empty to leave it out.",
        services=("business_app",),
        validate=optional_url,
    ),
    SettingDef(
        key="COMPANY_YOUTUBE_URL",
        group="company",
        section="links",
        type="str",
        default=FLASK_CONFIG,
        label="YouTube channel link",
        description="The company's YouTube channel. Listed in the website's structured data and the public product "
        "and loyalty feeds. Leave empty to leave it out.",
        services=("business_app",),
        validate=optional_url,
    ),
    SettingDef(
        key="COMPANY_GOOGLE_BUSINESS_URL",
        group="company",
        section="links",
        type="str",
        default=FLASK_CONFIG,
        label="Google Business Profile link",
        description="The company's Google Business Profile (Google Maps listing). Listed in the website's "
        "structured data, the public product and loyalty feeds, on the sources page and in llms.txt. Leave empty to "
        "leave it out (llms.txt then links a Google Maps search for the brand).",
        services=("business_app",),
        validate=optional_url,
    ),
    SettingDef(
        key="COMPANY_YANDEX_BUSINESS_URL",
        group="company",
        section="links",
        type="str",
        default=FLASK_CONFIG,
        label="Yandex Business listing link",
        description="The company's Yandex Business (Yandex Maps) listing. Listed in the website's structured data, "
        "the public product and loyalty feeds, on the sources page and in llms.txt. Leave empty to leave it out "
        "(llms.txt then links a Yandex Maps search for the brand).",
        services=("business_app",),
        validate=optional_url,
    ),
    SettingDef(
        key="COMPANY_TWOGIS_URL",
        group="company",
        section="links",
        type="str",
        default=FLASK_CONFIG,
        label="2GIS listing link",
        description="The company's 2GIS listing. Listed in the website's structured data and the public product "
        "and loyalty feeds. Leave empty to leave it out.",
        services=("business_app",),
        validate=optional_url,
    ),
    # ── Search engines and web analytics (every public page's <head>, the sitemap, IndexNow) ──
    SettingDef(
        key="GA4_MEASUREMENT_ID",
        group="company",
        section="search",
        type="str",
        default=FLASK_CONFIG,
        label="Google Analytics 4 measurement id",
        description="The website's Google Analytics 4 measurement id, G- and capitals or digits (such as "
        "G-AB12CD34EF). Every public page loads Google Analytics with it. Leave empty to load no Google Analytics.",
        services=("business_app",),
        validate=ga4_measurement_id,
    ),
    SettingDef(
        key="YANDEX_METRICA_ID",
        group="company",
        section="search",
        type="str",
        default=FLASK_CONFIG,
        label="Yandex Metrica counter",
        description="The website's Yandex Metrica counter number, digits only. Every public page loads Yandex "
        "Metrica with it. Leave empty to load no Yandex Metrica.",
        services=("business_app",),
        validate=yandex_metrica_id,
    ),
    SettingDef(
        key="GOOGLE_SITE_VERIFICATION",
        group="company",
        section="search",
        type="str",
        default=FLASK_CONFIG,
        label="Google Search Console verification code",
        description="The code Google Search Console gives for the HTML tag method, the code alone without "
        "google-site-verification=. Every public page carries it in a meta tag. Leave empty when the site is "
        "verified another way (such as a DNS record).",
        services=("business_app",),
        validate=site_verification_token,
    ),
    SettingDef(
        key="YANDEX_SITE_VERIFICATION",
        group="company",
        section="search",
        type="str",
        default=FLASK_CONFIG,
        label="Yandex Webmaster verification code",
        description="The code Yandex Webmaster gives for the meta tag method, the code alone without "
        "yandex-verification:. Every public page carries it in a meta tag. Leave empty when the site is verified "
        "another way.",
        services=("business_app",),
        validate=site_verification_token,
    ),
    SettingDef(
        key="BING_SITE_VERIFICATION",
        group="company",
        section="search",
        type="str",
        default=FLASK_CONFIG,
        label="Bing Webmaster verification code",
        description="The code Bing Webmaster Tools gives for the meta tag method (msvalidate.01). Every public page "
        "carries it in a meta tag. Leave empty when the site is verified another way.",
        services=("business_app",),
        validate=site_verification_token,
    ),
    SettingDef(
        key="INDEXNOW_ENABLED",
        group="company",
        section="search",
        type="bool",
        default=FLASK_CONFIG,
        label="Tell Bing and Yandex about page changes (IndexNow)",
        description="When on, a change to what a public product page says (name, price, photos, switched on or off) "
        "asks Bing and Yandex through IndexNow to re-read every public page of the website, shortly after the "
        "change. Off: nothing is sent.",
        services=("business_app", "celery_worker"),
        warning="Switch it on only where the website address is the public site: it asks Bing and Yandex to re-read "
        "that address's pages.",
    ),
    SettingDef(
        key="INDEXNOW_COUNTDOWN_SECONDS",
        group="company",
        section="search",
        type="int",
        default=lambda: 60,
        label="IndexNow wait after a change",
        description="How long after a public product change the IndexNow submission is sent. Every change made in "
        "that time goes out in the same one submission.",
        unit="seconds",
        min=10,
        # Well under the Redis broker's visibility timeout (kombu default 3600 s, task_acks_late on): a countdown that
        # long is redelivered while it waits and sends a second submission.
        max=1800,
        # The price-change worker's base_price write runs the after-commit IndexNow hook, so the worker reads it too.
        services=("business_app", "celery_worker"),
    ),
    SettingDef(
        key="SEO_STATIC_SITEMAP_LASTMOD",
        group="company",
        section="search",
        type="str",
        default=lambda: "",
        label="Sitemap date of the fixed pages",
        description="The last-changed date the sitemap gives search engines for the fixed pages (home, shop, about, "
        "contact, policies, FAQ), written YYYY-MM-DD. Leave empty to use the date their page files last changed.",
        services=("business_app",),
        validate=optional_iso_date,
    ),
]
