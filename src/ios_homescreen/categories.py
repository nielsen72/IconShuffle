"""Suggest folders for the loose apps on the home screen.

Everything is decided on this computer: no App Store lookup and no request of any kind.
An app's category comes from, in this order, Apple's own apps by bundle id, well-known
apps by name, the category the app declares about itself (``LSApplicationCategoryType``),
and telling words in its name. An app none of these knows gets no suggestion and stays
where it is.

Only apps that lie directly on a page are touched: the dock, widgets, web clips, web apps
and the apps already in folders keep their places.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterable, Mapping
from typing import Any

# The order the editor shows them in. Their names are in the translations (category.*).
CATEGORIES = (
    "social",
    "work",
    "official",
    "finance",
    "shopping",
    "food",
    "travel",
    "health",
    "home",
    "photo",
    "entertainment",
    "news",
    "education",
    "games",
    "utilities",
)
FOLDER_PAGE = 9
MIN_APPS = 2

# Apps people want within reach. They are never suggested for a folder.
_LEAVE_OUT = frozenset(
    {
        "com.apple.mobilephone",
        "com.apple.MobileSMS",
        "com.apple.mobilesafari",
        "com.apple.camera",
        "com.apple.Preferences",
        "com.apple.AppStore",
    }
)

_APPLE = {
    "com.apple.facetime": "social",
    "com.apple.MobileAddressBook": "social",
    "com.apple.mobilemail": "work",
    "com.apple.mobilecal": "work",
    "com.apple.reminders": "work",
    "com.apple.mobilenotes": "work",
    "com.apple.freeform": "work",
    "com.apple.journal": "work",
    "com.apple.Pages": "work",
    "com.apple.Numbers": "work",
    "com.apple.Keynote": "work",
    "com.apple.Passbook": "finance",
    "com.apple.stocks": "finance",
    "com.apple.store.Jolly": "shopping",
    "com.apple.Maps": "travel",
    "com.apple.Health": "health",
    "com.apple.Fitness": "health",
    "com.apple.Home": "home",
    "com.apple.mobileslideshow": "photo",
    "com.apple.iMovie": "photo",
    "com.apple.clips": "photo",
    "com.apple.Music": "entertainment",
    "com.apple.tv": "entertainment",
    "com.apple.podcasts": "entertainment",
    "com.apple.MobileStore": "entertainment",
    "com.apple.mobilegarageband": "entertainment",
    "com.apple.news": "news",
    "com.apple.iBooks": "news",
    "com.apple.calculator": "utilities",
    "com.apple.compass": "utilities",
    "com.apple.measure": "utilities",
    "com.apple.VoiceMemos": "utilities",
    "com.apple.Magnifier": "utilities",
    "com.apple.DocumentsApp": "utilities",
    "com.apple.Passwords": "utilities",
    "com.apple.shortcuts": "utilities",
    "com.apple.Translate": "utilities",
    "com.apple.weather": "utilities",
    "com.apple.mobiletimer": "utilities",
    "com.apple.tips": "utilities",
    "com.apple.Bridge": "utilities",
    "com.apple.findmy": "utilities",
}

# Names as they stand under the icon, compared without case and punctuation.
_KNOWN = {
    "social": """
        Facebook, Messenger, Instagram, WhatsApp, WhatsApp Business, Snapchat, TikTok, X,
        Twitter, Threads, Reddit, Discord, Telegram, Signal, LinkedIn, Pinterest, BeReal,
        Viber, WeChat, LINE, Skype, Tinder, Bumble, Hinge, Happn, Mastodon, Bluesky,
        Jodel, Nextdoor, Nabohjælp, Boblberg, Tumblr, Clubhouse, Twitch""",
    "work": """
        Outlook, Gmail, Teams, Microsoft Teams, Slack, Zoom, Word, Excel, PowerPoint,
        OneNote, OneDrive, SharePoint, Microsoft 365, Microsoft 365 Copilot, Google Docs,
        Docs, Sheets, Slides, Google Drive, Drive, Google Calendar, Google Keep, Google
        Meet, Meet, Notion, Evernote, Trello, Asana, Jira, Todoist, Dropbox, Box, Spark,
        Proton Mail, Planday, Planner, Microsoft To Do, To Do, ClickUp, monday, Miro,
        Figma, Webex, GitHub, ChatGPT, Claude, Gemini, Copilot, Perplexity, Adobe Acrobat,
        Acrobat, Goodnotes, DocuSign, Salesforce, e-conomic, Dinero, Billy, Zenegy,
        TimeTree""",
    "official": """
        MitID, e-Boks, Digital Post, mit.dk, Borger.dk, Kørekort, Sundhedskort,
        Sundhedskortet, MinSundhed, Min Sundhed, MinLæge, Min Læge, Medicinkortet, MinSP,
        Min SP, Sundhed.dk, Coronapas, SKAT, 112 App, 112, MitHjem, Politi, SIRENEN,
        S!RENEN, NemID, MitID Erhverv, Digitalt ID, BankID, Digital tegnebog, Digital
        identitetstegnebog""",
    "finance": """
        MobilePay, Danske Bank, Mobilbank DK, Nordea, Nordea Mobile, Jyske Bank, Jyske
        Mobilbank, Sydbank, Nykredit, Lunar, Spar Nord, Arbejdernes Landsbank, Lån & Spar,
        Sparekassen Kronjylland, Sparekassen Danmark, Sparekassen Sjælland-Fyn, Revolut,
        N26, Wise, PayPal, Klarna, Nordnet, Saxo, SaxoInvestor, SaxoTrader, eToro,
        Coinbase, Binance, Kraken, Spiir, June, PFA, Mit PFA, PensionDanmark, Velliv, ATP,
        Danica, AP Pension, Splitwise, Curve, American Express, Amex, Mastercard, Swish,
        Vipps, Venmo, Cash App, Robinhood, Tryg, Topdanmark, Alm. Brand, Codan, GF""",
    "shopping": """
        Amazon, eBay, Zalando, Zalando Lounge, H&M, IKEA, DBA, GulogGratis, Vinted,
        Trendsales, Reshopper, Temu, SHEIN, AliExpress, Wish, Etsy, ASOS, Boozt, Matas,
        Normal, JYSK, Elgiganten, Power, Proshop, Magasin, Goodie, Illum, Sephora, Nike,
        SNKRS, Adidas, Zara, Uniqlo, Bilka, Føtex, Netto, Netto Plus, Rema 1000, Scan
        Selv, Lidl Plus, Lidl, Coop, Coop App, SuperBrugsen, Nemlig, nemlig.com, MENY,
        SPAR, Aldi, Salling, Salling Group, Plus Appen, 365discount, eTilbudsavis, Tjek,
        Minetilbud, PriceRunner, Silvan, Bauhaus, Jem & Fix, Harald Nyborg, Flying Tiger,
        Apple Store, PostNord, GLS, DAO, Bring, UPS, DHL, FedEx, Parcel, 17TRACK, Shop,
        Saxo.com, Bilbasen, Lauritz, Lauritz.com, Auktionshuset, Imerco, Coolshop, Kop &
        Kande""",
    "food": """
        Wolt, Just Eat, Too Good To Go, Uber Eats, DoorDash, Deliveroo, Foodora,
        Hungry.dk, Vivino, Untappd, McDonald's, Burger King, KFC, Starbucks, Espresso
        House, Joe & The Juice, Joe, Sunset, Domino's, Domino's Pizza, Nespresso,
        HelloFresh, RetNemt, Aarstiderne, Simple Feast, Dinner Booking, DinnerBooking,
        EarlyBird, OpenTable, TheFork, Valdemarsro, Samsung Food, Paprika, Tasty,
        Lagkagehuset, Ole & Steen, 7-Eleven, Kitchen Stories, Madplan, Madens Verden,
        Opskrifter""",
    "travel": """
        Google Maps, Waze, Rejseplanen, Rejsekort, Rejsekortet, Rejsebillet, DSB, DSB App,
        DOT Billetter, DOT, DOT Tickets, Mobilbilletter, Midttrafik, Midttrafik app,
        Sydtrafik, Fynbus, Nordjyllands Trafikselskab, Movia, Metro, Letbanen, FlixBus,
        Kombardo, Uber, Bolt, Lyft, TIER, Lime, Voi, Dott, Donkey Republic, Dantaxi, TAXA
        4x35, 4x35, Viggo, GreenMobility, GoMore, Green Mobility, SHARE NOW, Hertz, Sixt,
        Europcar, Airbnb, Booking, Booking.com, Hotels.com, Expedia, Momondo, Skyscanner,
        Kayak, Trivago, Tripadvisor, SAS, Norwegian, Ryanair, easyJet, KLM, Lufthansa,
        Emirates, Flightradar24, Flighty, TripIt, Trip.com, CPH Airport, Københavns
        Lufthavn, Billund Lufthavn, Interrail, Rail Planner, Omio, Citymapper, EasyPark,
        ParkMan, PARKPARK, Q-Park, Apcoa Flow, ParkOne, Parkering, OK, Q8, Circle K,
        Shell, F24, Uno-X, INGO, Clever, Spirii, Monta, E.ON Drive, Tesla, Tesla
        Supercharger, Chargemap, PlugShare, Øresundsbron, Storebælt, BroBizz, Molslinjen,
        Scandlines, FDM, Maps.me, HERE WeGo, Komoot, AllTrails, what3words, TUI, Spies,
        Bravo Tours""",
    "health": """
        Strava, Garmin Connect, Connect, Fitbit, Nike Run Club, NRC, Runkeeper,
        MyFitnessPal, Lifesum, YAZIO, Endomondo, Zwift, TrainingPeaks, WHOOP, Oura,
        Withings, Withings Health Mate, Polar Flow, Suunto, Samsung Health, Google Fit,
        SATS, Fitness World, PureGym, LOOP Fitness, FitnessX, Calm, Headspace, Flo, Clue,
        Sleep Cycle, Pillow, Freeletics, Peloton, AutoSleep, Waterllama, Apotekeren,
        Apotek, Medisafe, Kontaktlinser, Golfbox, Rankedin, MATCHi, Playtomic, Holdsport,
        SportMember, Conventus, HRV4Training, Hevy, Strong, Seven, Zepp, Mi Fitness,
        Huawei Health, Skridttæller""",
    "home": """
        Philips Hue, Hue, Sonos, Google Home, SmartThings, IKEA Home smart, Home
        Assistant, Homey, Ring, Arlo, Verisure, Nest, Netatmo, Tado, Danfoss Ally,
        Danfoss, Yale Home, Yale Access, Yale, Nuki, Danalock, Tuya Smart, Smart Life,
        Shelly, Roborock, iRobot, iRobot Home, Mi Home, Xiaomi Home, Ecovacs Home, Dyson
        Link, MyDyson, Husqvarna, Automower Connect, GARDENA, Home Connect, Miele, LG
        ThinQ, Samsung SmartThings, Electrolux, Alexa, Amazon Alexa, Bose, Bose Music,
        Bang & Olufsen, HEOS, Eufy, eufy Security, TP-Link Tapo, Tapo, Kasa, Tibber,
        Watts, Watts DK, Min Strøm, MinStrøm, True Energy, Barry, Norlys, Andel Energi,
        EWII, eForsyning, Nanoleaf, Govee Home, Deco, UniFi, UniFi Protect, Eve, Aqara
        Home, G4S, Dahua, Reolink, Ajax""",
    "photo": """
        Google Photos, Google Fotos, Lightroom, Photoshop Express, Snapseed, VSCO, Canva,
        CapCut, InShot, Facetune, Picsart, Halide, Darkroom, Splice, LumaFusion, GoPro,
        GoPro Quik, Quik, DJI Fly, DJI Mimo, Insta360, Photomator, Pixelmator, Procreate
        Pocket, Polaroid, Prisma, Flickr, 500px, Canon Camera Connect, Remini, Edits,
        Final Cut Camera, Blackmagic Camera, CEWE Fotoverden, CEWE, Shutterfly,
        FotoKnudsen, iMovie, Adobe Express""",
    "entertainment": """
        YouTube, YouTube Music, Netflix, Spotify, Disney+, HBO Max, Max, Prime Video,
        Viaplay, TV 2 Play, TV2 PLAY, DRTV, DR TV, DR LYD, DR Ramasjang, Ramasjang,
        SkyShowtime, Apple TV, Plex, VLC, Infuse, Tidal, SoundCloud, Deezer, Shazam,
        Audible, Podimo, Mofibo, Storytel, Nextory, Saxo Premium, eReolen, eReolen Go,
        Overcast, Pocket Casts, Castbox, TuneIn, Filmstriben, Nordisk Film, Nordisk Film
        Biografer, Biograf, Cinemaxx, Ebillet, IMDb, Letterboxd, TV Time, Ticketmaster,
        Billetlugen, Songkick, Bandsintown, Discovery+, Paramount+, Hulu, Yousee, YouSee
        Musik, Stofa, Allente, TV Guide, tv tid, TVTid, Radioplay, Radio Play,
        Crunchyroll, MUBI, GarageBand, Tivoli, LEGOLAND, Roskilde Festival, Danske Spil,
        Oddset, Lotto""",
    "news": """
        DR, DR Nyheder, DR Minutter, DR LIVE, TV 2 Nyheder, TV 2, TV2, TV 2 ØSTJYLLAND,
        TV2 Østjylland, Politiken, Berlingske, Jyllands-Posten, JP, B.T., BT, Ekstra
        Bladet, Børsen, Information, Kristeligt Dagblad, Zetland, Avisen, Weekendavisen,
        Altinget, Ritzau, Finans, Version2, Ingeniøren, Nordjyske, Fyens, Fyens
        Stiftstidende, JydskeVestkysten, Stiften, TV 2 SPORT, TV 2 Fodbold, BBC News, BBC,
        CNN, The New York Times, NYTimes, NYT, The Guardian, Guardian, Reuters, AP News,
        Bloomberg, The Economist, Economist, Financial Times, FT, WSJ, Washington Post,
        Flipboard, Feedly, Medium, Substack, Google News, Kindle, Goodreads, Pocket,
        Instapaper, Biblioteket, Wikipedia, Tipsbladet, Bold, Bold.dk, FlashScore,
        LiveScore, FotMob, SofaScore, OneFootball, ESPN, Readly, Flipp, Wype""",
    "education": """
        Duolingo, Babbel, Memrise, Quizlet, Kahoot!, Khan Academy, Coursera, Udemy,
        Photomath, Aula, Lectio, Lectio Plus, MinUddannelse, Min Uddannelse, Studie+,
        itslearning, Moodle, Canvas, Canvas Student, Brightspace, Brightspace Pulse,
        Skoletube, Ordbogen, Ordbogen.com, Den Danske Ordbog, DDO, Busuu, Brilliant, Anki,
        AnkiMobile, Famly, Børneliv, Børneintra, GeoGebra, Nature Guide, Seek,
        iNaturalist, Merlin Bird ID, Merlin, Teoriprøve, Teori, Poio, Lingvist, Drops,
        Skolelife, Meebook, Google Classroom, Classroom""",
    "games": """
        Wordfeud, Candy Crush, Candy Crush Saga, Candy Crush Soda, Clash of Clans, Clash
        Royale, Brawl Stars, Minecraft, Roblox, Pokémon GO, Pokemon GO, Among Us, Subway
        Surfers, Subway Surf, Angry Birds, Angry Birds 2, Monopoly GO!, Royal Match,
        Gardenscapes, Homescapes, Hay Day, Chess, Chess.com, Lichess, Sudoku, Sudoku.com,
        Solitaire, Kabale, NYT Games, Wordle, Wordscapes, Fortnite, PUBG MOBILE, Call of
        Duty, Genshin, Genshin Impact, Steam, Xbox, PS App, PlayStation App, PS Remote
        Play, Nintendo Switch App, Nintendo Switch Online, Geometry Dash, Plague Inc.,
        Monument Valley, Alto's Odyssey, Stardew Valley, Mario Kart, Mario Kart Tour,
        Super Mario Run, Block Blast!, 2048, Tetris, Hearthstone, Words With Friends,
        Trivia Crack, QuizDuel, QuizKampen, Quizdanmark, Yatzy, Ludo, Ludo King, Toca
        World, Toca Life, Toca Boca, LEGO, Duplo World, Asphalt, EA SPORTS FC, FIFA,
        Football Manager, Holdet, Holdet.dk, Fantasy, Premier League, Backgammon,
        GeoGuessr, Retro Bowl, Vampire Survivors, Balatro""",
    "utilities": """
        Chrome, Google Chrome, Firefox, Edge, Microsoft Edge, Brave, Opera, DuckDuckGo,
        Google, Google Translate, Oversæt, Google Authenticator, Authenticator, Microsoft
        Authenticator, Authy, 1Password, Bitwarden, LastPass, Dashlane, NordPass, Proton
        Pass, NordVPN, ExpressVPN, Proton VPN, Mullvad VPN, Surfshark, Tailscale,
        WireGuard, Cisco Secure Client, AnyConnect, TeamViewer, AnyDesk, RD Client,
        Windows App, DMI, DMI Vejr, YR, Yr.no, Vejr, Windy, Windy.com, Weather Pro,
        AccuWeather, CARROT Weather, BlitzOrtung, Rain Alarm, Speedtest, Fing, Files, HP
        Smart, HP, Epson iPrint, Epson Smart Panel, Canon PRINT, Brother Mobile Connect,
        Adobe Scan, Genius Scan, Scanner Pro, CamScanner, Scanbot, Widgetsmith,
        Truecaller, Mit TDC, Telenor, Mit Telenor, Telia, Mit Telia, 3, Mit 3, Mit OiSTER,
        OiSTER, CBB, Mit CBB, Telmore, Lebara, Find My, Life360, AirTag, Tile, Flashlight,
        QR Reader, QR Code Reader, Documents, Carrot, Commander One, iTranslate, DeepL,
        Home Screen""",
}  # fmt: skip

_DECLARED = {
    "books": "news",
    "business": "work",
    "developer-tools": "utilities",
    "education": "education",
    "entertainment": "entertainment",
    "finance": "finance",
    "food-and-drink": "food",
    "games": "games",
    "graphics-design": "photo",
    "healthcare-fitness": "health",
    "magazines-newspapers": "news",
    "medical": "health",
    "music": "entertainment",
    "navigation": "travel",
    "news": "news",
    "photography": "photo",
    "productivity": "work",
    "reference": "news",
    "shopping": "shopping",
    "social-networking": "social",
    "sports": "news",
    "travel": "travel",
    "utilities": "utilities",
    "video": "entertainment",
    "weather": "utilities",
}

# Whole words, and endings for the compounds Danish and German are full of ("sparebank").
_WORDS = {
    "finance": "bank banking mobilbank netbank sparekasse sparekassen pension forsikring "
    "insurance wallet invest crypto budget",
    "shopping": "shop shopping outlet webshop tilbud butik",
    "food": "pizza burger sushi restaurant cafe recipes opskrifter coffee kaffe takeaway",
    "travel": "taxi taxa parkering parking airlines airways flight flights hotel hotels lufthavn "
    "airport bus rejse rejser travel charging ladestander maps",
    "health": "fitness workout yoga running løb træning health sundhed sleep gym golf padel "
    "meditation apotek læge tandlæge",
    "home": "smarthome thermostat doorbell",
    "photo": "photo photos foto fotos camera kamera",
    "entertainment": "radio podcast podcasts music musik movies film biograf biografer tv stream",
    "news": "news nyheder avis avisen dagblad dagbladet stiftstidende folkeblad",
    "education": "learn learning skole school ordbog dictionary",
    "games": "game games spil puzzle solitaire sudoku chess skak quiz poker racing",
    "utilities": "vpn scanner calculator lommeregner weather vejr authenticator flashlight "
    "browser translate printer",
}
_ENDINGS = {
    "bank": "finance",
    "sparekasse": "finance",
    "forsikring": "finance",
    "biograf": "entertainment",
    "spillet": "games",
    "avisen": "news",
    "dagblad": "news",
}
_NOT_WORD = re.compile(r"[^\w]+", re.UNICODE)


def _plain(name: str) -> str:
    return " ".join(_NOT_WORD.sub(" ", name.casefold()).split())


def _index() -> dict[str, str]:
    names: dict[str, str] = {}
    for category, listed in _KNOWN.items():
        for name in listed.split(","):
            names.setdefault(_plain(name), category)
    names.pop("", None)
    return names


_NAMES = _index()
_WORD_INDEX = {word: category for category, words in _WORDS.items() for word in words.split()}


def _by_name(plain: str) -> str | None:
    """The whole name, or a known name followed by more ("Duolingo language lessons").
    Short known names only count as the whole name: "DR" must not claim "Dr Driving"."""
    if plain in _NAMES:
        return _NAMES[plain]
    words = plain.split()
    for end in range(len(words) - 1, 0, -1):
        start = " ".join(words[:end])
        if len(start) >= 6 and start in _NAMES:
            return _NAMES[start]
    return None


def _by_words(plain: str) -> str | None:
    for word in plain.split():
        if word in _WORD_INDEX:
            return _WORD_INDEX[word]
        for ending, category in _ENDINGS.items():
            if word.endswith(ending):
                return category
    return None


def _declared(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    last = value.rsplit(".", 1)[-1].removeprefix("app-category-")
    return "games" if last.endswith("-games") else _DECLARED.get(last)


# App Store genres (``primaryGenreId`` from the iTunes Lookup API, see appstore.py).
# Lifestyle and Stickers say too little to pick a folder.
_STORE_GENRES = {
    6000: "work",  # Business
    6001: "utilities",  # Weather
    6002: "utilities",  # Utilities
    6003: "travel",  # Travel
    6004: "news",  # Sports
    6005: "social",  # Social Networking
    6006: "news",  # Reference
    6007: "work",  # Productivity
    6008: "photo",  # Photo & Video
    6009: "news",  # News
    6010: "travel",  # Navigation
    6011: "entertainment",  # Music
    6013: "health",  # Health & Fitness
    6014: "games",  # Games
    6015: "finance",  # Finance
    6016: "entertainment",  # Entertainment
    6017: "education",  # Education
    6018: "news",  # Books
    6020: "health",  # Medical
    6021: "news",  # Magazines & Newspapers
    6022: "shopping",  # Catalogs
    6023: "food",  # Food & Drink
    6024: "shopping",  # Shopping
    6026: "utilities",  # Developer Tools
    6027: "photo",  # Graphics & Design
}


def _store(value: Any) -> str | None:
    return _STORE_GENRES.get(value) if isinstance(value, int) else None


def classify(ident: str, meta: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """``(category, source)``: one of :data:`CATEGORIES` and ``"appstore"`` when the App
    Store genre (``meta["store_genre"]``) decided it, else ``"guess"``; ``(None, None)``
    when nothing says what the app is.

    Apple's own apps and well-known names come first, since they are checked by hand;
    then the App Store genre; then the category the app declares and words in its name.
    """
    if ident in _LEAVE_OUT:
        return None, None
    if ident in _APPLE:
        return _APPLE[ident], "guess"
    plain = _plain(str(meta.get("name", "")))
    known = _by_name(plain)
    if known:
        return known, "guess"
    store = _store(meta.get("store_genre"))
    if store:
        return store, "appstore"
    guess = _declared(meta.get("category")) or _by_words(plain)
    return (guess, "guess") if guess else (None, None)


def categorize(ident: str, meta: Mapping[str, Any]) -> str | None:
    """One of :data:`CATEGORIES`, or ``None`` when nothing says what the app is."""
    return classify(ident, meta)[0]


def _items(page: Any) -> list[Any]:
    return list((page.get("items") if isinstance(page, Mapping) else page) or [])


def _folders(layout: Mapping[str, Any]) -> set[str]:
    items = [*(layout.get("dock") or []), *(x for p in layout.get("pages", []) for x in _items(p))]
    return {
        str(x.get("name", "")).strip().casefold()
        for x in items
        if isinstance(x, Mapping) and x.get("type") == "folder"
    }


def suggest_folders(
    layout: Mapping[str, Any],
    apps: Mapping[str, Any],
    *,
    names: Mapping[str, str] | None = None,
    keep_first_page: bool = False,
) -> list[dict[str, Any]]:
    """Every loose app of a view-layout with the category suggested for it.

    ``names`` are the folder names the editor will use. A category with a single app gets
    no folder of its own (its ``category`` is ``None``) unless a folder with that name is
    already there to take it.
    """
    found = []
    for number, page in enumerate(layout.get("pages", [])):
        if keep_first_page and number == 0:
            continue
        for item in _items(page):
            if isinstance(item, Mapping) and item.get("type") == "app":
                ident = str(item.get("id", ""))
                # The read's name is in the phone's language; the icon's own name wins.
                meta = {**(apps.get(ident) or {}), "name": item.get("name") or ident}
                found.append(
                    {"id": ident, "name": str(meta["name"]), "category": categorize(ident, meta)}
                )
    existing = _folders(layout)
    counts: dict[str | None, int] = {}
    for app in found:
        counts[app["category"]] = counts.get(app["category"], 0) + 1
    for app in found:
        category = app["category"]
        name = str((names or {}).get(category, "")).strip().casefold() if category else ""
        if category and counts[category] < MIN_APPS and name not in existing:
            app["category"] = None
    return found


def group_into_folders(
    layout: Mapping[str, Any], groups: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """The view-layout with each group's loose apps moved into a folder.

    A group is ``{"name", "apps": [ids]}``. Its folder is the one with that name if there
    is one, else a new one where the group's first app was. Ids that are not loose apps on
    a page are ignored, so nothing in the dock or a folder can move. Pages left empty go.
    """
    wanted: dict[str, str] = {}
    titles: dict[str, str] = {}
    for group in groups:
        title = str(group.get("name", "")).strip()
        if not title:
            continue
        key = title.casefold()
        titles.setdefault(key, title)
        for ident in group.get("apps", []):
            wanted.setdefault(str(ident), key)

    dock = [dict(x) if isinstance(x, Mapping) else x for x in layout.get("dock", [])]
    pages = [
        [dict(x) if isinstance(x, Mapping) else x for x in _items(page)]
        for page in layout.get("pages", [])
    ]
    folders: dict[str, dict[str, Any]] = {}
    for item in [*dock, *(x for page in pages for x in page)]:
        if isinstance(item, dict) and item.get("type") == "folder":
            folders.setdefault(str(item.get("name", "")).strip().casefold(), item)

    moved: dict[str, list[Any]] = {}
    out = []
    for page in pages:
        kept = []
        for item in page:
            loose = isinstance(item, dict) and item.get("type") == "app"
            key = wanted.get(str(item.get("id"))) if loose else None
            if key is None:
                kept.append(item)
                continue
            if key not in folders:
                folders[key] = {
                    "type": "folder",
                    "id": f"auto-{secrets.token_hex(6)}",
                    "name": titles[key],
                    "cells": 1,
                    "pages": [],
                }
                kept.append(folders[key])
            moved.setdefault(key, []).append(item)
        if kept or not page:
            out.append({"items": kept})
    for key, items in moved.items():
        # Fill the folder's last page first; the pages before it stay as they are.
        inner = [list(page) for page in folders[key].get("pages", [])] or [[]]
        last = [*inner.pop(), *items]
        chunks = [last[i : i + FOLDER_PAGE] for i in range(0, len(last), FOLDER_PAGE)]
        folders[key]["pages"] = [*inner, *chunks]
    return {"dock": dock, "pages": out}
