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
    # 16 Dec
    "bulk_proof": True,       # Companies House register firms: number / registered postcode on the site + the
                              # register row (or one profile call) confirm corporate; virtual offices never prove
    "segment_words2": True,   # letting / management / surveying / housing / claims / short-let wordings
    "fact_more": True,        # 'Our portfolio ...', 'With over 20 years' experience, we ...', management sentences
                              # with gardens/parking, and an extra about/services page when nothing usable was read
    # 15 Dec (agent 13)
    "legal_pages": True,      # nothing corporate on the usual pages: up to 3 privacy / terms / complaints / cookie
                              # pages, same rule (own Ltd / number, active at Companies House) + a tie to the firm
    # 16 Dec (agent 6)
    "segment_record": True,   # site shows no target type: an official record can (block companies care of the firm,
                              # SIC 68320 in the register, TPI / FIA member, TPO member with a management name)
    "activity": True,         # still alive (Ray 16 Dec 02:18): Companies House overdue / strike-off / dormant,
                              # placeholder or stale sites with no other sign of life, non-English sites
    "oddities": True,         # weird-lead rules (agent 6 audit 16 Dec): installers / trainers / home-care / finance
                              # dropped by their own name or headline; water hygiene / compliance / H&S -> finders
    "junk_names": True,       # IMP6 16 Dec: web-search names that are page titles ('London EC2M', 'Brentwood
                              # Brentwood') -> the Companies House name or og:site_name; neither -> re-check, no send
    # 16 Dec (IMP3b, AI cost)
    "segment_ai_last": True,  # the paid AI segment call (free rules undecided) runs after area / PECR / still-alive,
                              # on half the text, cached per website for 90 days
    "segment_gate": "auto",   # no property-world words at all: shadow-ask the AI until 150 answers show <=2% targets,
                              # then skip the paid call for such sites ('on' / 'off' to force)
    # 16 Dec (ENH1, approved 03:08 for Ray, strict)
    "name_domain_postcode": True,  # nothing else proves corporate: the site's own name (domain label / headline /
                              # legal name) is exactly an ACTIVE company's, a site postcode is its registered office
                              # or a current officer's address, and nothing on the site names another entity / a sole
                              # trader (checker/namepostcode.py)
    "ndp_more_page": True,    # ENH1 2nd step: that proof's name test passed but no postcode on the pages read -> ONE
                              # more page of the firm's own site ('find us' / contact / about link), same rule
    "landlords": True,        # ENH1 (Ray 16 Dec 03:00 'its about lead'): companies that own homes and let / look after
                              # them are leads (core); finance / investment-only firms out; the 'property sourcing'
                              # drop spares firms that manage homes (checker/landlords.py)
    "finance_legal_judge": True,  # ENH1: the 'mortgage broker / conveyancer' drop stands only for firms whose business
                              # IS mortgages / conveyancing / law; surveyors and agents are judged as what they are
    "area_districts": True,   # BUG1 16 Dec: London district names (Streatham, Shepherd's Bush ...) count like a borough
                              # name when the site shows no postcode; such a site also gets the one more page read
    "area_script_pc": True,   # LEAD3 16 Dec: a postcode of ours kept only in the page's inline scripts places a site
                              # that shows no postcode of its own (never makes a firm 'outside'; never PECR proof)
    "area_more": True,        # ENH1: area check also reads the wider postcodes, ONE more page when the site shows an
                              # in-area sign, and a London / nearby landline when the site shows no postcode at all
    "ch_agent_number": True,  # ENH1: a block-company managing agent's Companies House number proves corporate when the
                              # company is active, its number / exact name is on the site and no other entity is named
    "umbrella": True,         # ENH1: membership / umbrella bodies, directories and redress schemes are not leads (a
                              # member body that runs its own homes stays); verified, never-contacted ones out once
                              # (reversible: python -m leadbot.checker.umbrella --undo --apply)
    # 16 Dec (BUG1, coordinator: live V&M LETTINGS LTD dropped as a deal sourcer)
    "lettings_name": True,    # a firm whose own name says Lettings / Property Management is not dropped by the page
                              # words of the 'property sourcing' / 'inventory clerk' rules (checker/firm_types.judged)
    # 17 Dec (ENH-A, Ray's 16 Dec inbox: H&T EXPERTS a security firm labelled 'housing association', ARONCORP in Alton)
    "security_firms": True,   # manned-guarding / security-officer / keyholding firms are not leads (oddities 'security')
    "area_county_districts": True,  # postcode districts of Hampshire / Oxfordshire / Suffolk inside postcode areas we
                              # otherwise cover (GU34 Alton, RG21 Basingstoke, RG9 Henley, CO10 Sudbury ...) are
                              # outside our area (Ray's area: London + Herts, Essex, Kent, Surrey, Sussex, Berks,
                              # Bucks, Beds) - rules.OUT_DISTRICTS
    # NET1 17 Dec: the stored address failed with a network error / 404 / 5xx (never a refusal) -> the site's other
    # spellings (home page, www <-> no www, http) are tried at once, not only by the 7-day second chance
    "home_alternates": True,
    "trade_names": True,      # TRADES1 17 Dec: a trade contractor's name (electrician, plumber, builder, maintenance /
                              # installation firm ...) is a competitor, not a lead (oddities 'trade'; Primelectrics)
    "drop_surveyors": False,  # OPEN DECISION (Ray): building / home-buyer surveyors are 'finders' in the lead plan;
                              # True drops them (oddities 'surveyor'). OFF until Ray says so.
    "ndp_known_number": True,  # PECR2 17 Dec: name+postcode proof also asks Companies House for the company number
                               # the finder already has (search can leave the exact company out of its 20 results)
}
# switches built OFF on purpose until Ray decides (every other switch above defaults ON)
OPEN_DECISIONS = frozenset({"drop_surveyors"})
