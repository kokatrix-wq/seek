from markupsafe import Markup

PATHS = {
    "ondes": "M2 14Q20 2 44 14T90 14M2 24Q20 12 44 24T90 24M2 34Q20 22 44 34T90 34",
    "losanges": "M7 24L24 7L41 24L24 41ZM33 24L50 7L67 24L50 41ZM59 24L76 7L93 24L76 41Z",
    "tech": "M2 32H24L38 18H72M12 42H32L46 28H82M28 10H50L60 2M42 40H62L72 30H90",
    "logistique": "M5 38C15 8 30 48 48 22S70 4 88 8M65 6L88 8L78 25M9 35l-4 3 2-6",
    "agro": "M10 44Q14 5 80 4Q64 41 10 44ZM11 43L72 9M24 35L24 22M38 27L39 15M38 27L55 28",
    "sante": "M1 27H24L32 16L40 39L52 7L61 27H88",
    "industrie": "M8 40V18L24 26V13L40 22V10L56 20H80V40ZM16 33H24M34 33H42M52 33H60",
    "finance": "M7 6V40H84M16 34L34 22L48 25L74 9M62 9H74V20",
    "commerce": "M8 7H83V38H8ZM19 15H36V30H19ZM43 15H73M43 22H64M43 29H71",
}


def motif(key):
    path = PATHS.get(key, PATHS["commerce"])
    return Markup(
        f'<svg aria-hidden="true" role="presentation" focusable="false" viewBox="0 0 94 48"><path d="{path}" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>'
    )
