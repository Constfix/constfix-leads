"""Switches for the false-reject fixes of 15 Dec (agent 12). All on in production; the read-only replay in
leadbot.tools.reject_sample turns them on one at a time to count how many past rejects each fix would recover."""
ON = {
    "sep_text": True,         # regex scans (postcodes, company numbers, phones, segment, area) on space-joined text
    "co_no": True,            # more company-number wordings; the VAT/FCA/charity exclusion looks only right before it
    "services_page": True,    # read one or two services pages when the home/about/contact pages show no segment
    "segment_words": True,    # target-type wordings that were missing (config types with no pattern)
    "corp_name": True,        # Companies House name match: short name, '|'-split names, the legal name the site gives
    "corp_fallthrough": True, # a number on the site that isn't an active company -> still try the name match
    "fact_pages": True,       # the AI reads the about page first, without menus / cookie banners
    "fact_quote": True,       # quote found on the page ignoring curly quotes / dashes / non-breaking spaces
    "fact_short": True,       # short concrete sentences ('We manage 140 blocks across Hackney.')
    "fact_lead": True,        # 'Founded in 1998, Acme manages ...' / 'Based in Croydon, we ...' turned round
}
