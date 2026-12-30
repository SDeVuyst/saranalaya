"""Event page themes. A theme sets the layout CSS and the defaults of every design field;
the admin can then override each field per event."""

FONT_PAIRS = {
    # key: (label, heading font, body font)
    "outfit": ("Outfit", "Outfit", "Outfit"),
    "playfair": ("Playfair Display + Lato", "Playfair Display", "Lato"),
    "fraunces": ("Fraunces + Nunito", "Fraunces", "Nunito"),
    "dmserif": ("DM Serif Display + Inter", "DM Serif Display", "Inter"),
    "oswald": ("Oswald + Inter", "Oswald", "Inter"),
    "cormorant": ("Cormorant Garamond + Work Sans", "Cormorant Garamond", "Work Sans"),
    "grotesk": ("Space Grotesk", "Space Grotesk", "Space Grotesk"),
}

THEMES = {
    "festival": {
        "label": "Festival",
        "description": "Donker, video over het hele scherm, warme kleuren. Voor concerten en feesten.",
        "defaults": {
            "color_primary": "#e55f09", "color_accent": "#f0a000", "color_mode": "dark",
            "font_pair": "outfit", "hero_layout": "cover", "hero_style": "video", "hero_overlay": 55, "button_style": "pill",
        },
    },
    "gala": {
        "label": "Gala",
        "description": "Donker met goud en schreefletters, foto in een gouden kader. Voor benefietdiners.",
        "defaults": {
            "color_primary": "#c9a227", "color_accent": "#7a1f2b", "color_mode": "dark",
            "font_pair": "playfair", "hero_layout": "framed", "hero_style": "image", "hero_overlay": 60, "button_style": "square",
        },
    },
    "sunrise": {
        "label": "Zonsopgang",
        "description": "Licht, warm en afgerond, foto links in een zachte vorm. Voor familiedagen en markten.",
        "defaults": {
            "color_primary": "#e85d04", "color_accent": "#2a9d8f", "color_mode": "light",
            "font_pair": "fraunces", "hero_layout": "split-left", "hero_style": "image", "hero_overlay": 35, "button_style": "rounded",
        },
    },
    "editorial": {
        "label": "Editoriaal",
        "description": "Wit, grote typografie, foto naast de titel. Voor lezingen en tentoonstellingen.",
        "defaults": {
            "color_primary": "#111111", "color_accent": "#e63946", "color_mode": "light",
            "font_pair": "dmserif", "hero_layout": "split", "hero_style": "image", "hero_overlay": 0, "button_style": "square",
        },
    },
    "sport": {
        "label": "Sport",
        "description": "Veel contrast, vet en energiek, schuin afgesneden foto. Voor loopwedstrijden en quizzen.",
        "defaults": {
            "color_primary": "#ffd400", "color_accent": "#00c2ff", "color_mode": "dark",
            "font_pair": "oswald", "hero_layout": "split", "hero_style": "image", "hero_overlay": 65, "button_style": "square",
        },
    },
    "arch": {
        "label": "Boog",
        "description": "Aardetinten en sierlijke letters, foto in een boogvorm. Voor eetfestijnen en cultuuravonden.",
        "defaults": {
            "color_primary": "#b4532a", "color_accent": "#5b7553", "color_mode": "light",
            "font_pair": "cormorant", "hero_layout": "split-left", "hero_style": "image", "hero_overlay": 40, "button_style": "pill",
        },
    },
    "studio": {
        "label": "Studio",
        "description": "Strak en modern met felle kleuren, foto met een harde schaduw. Voor workshops en beurzen.",
        "defaults": {
            "color_primary": "#2f3cff", "color_accent": "#ff5a36", "color_mode": "light",
            "font_pair": "grotesk", "hero_layout": "split", "hero_style": "image", "hero_overlay": 45, "button_style": "rounded",
        },
    },
}

THEME_CHOICES = [(key, t["label"]) for key, t in THEMES.items()]
FONT_CHOICES = [(key, f[0]) for key, f in FONT_PAIRS.items()]
DEFAULT_THEME = "festival"


def google_fonts_url(font_pair):
    _, heading, body = FONT_PAIRS.get(font_pair, FONT_PAIRS["outfit"])
    families = {heading, body}
    query = "&".join(f"family={f.replace(' ', '+')}:wght@400;600;700" for f in sorted(families))
    return f"https://fonts.googleapis.com/css2?{query}&display=swap"
