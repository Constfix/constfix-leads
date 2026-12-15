# Directory page shapes (agent 6, 15 Dec evening)

Hand-made from what WebFetch showed of the live pages (the workspace can't fetch these hosts): same headings,
labels, link texts, meta tags and order. Firm names, addresses and websites are made up (`*.example`), so nothing
here can be contacted. `{placeholders}` are filled by the tests.

- `rics_office.html`: ricsfirms.com office page, `/office/<id>/<Firm-Name>` (seen: /office/763860/Pure-Block-
  Management-Limited). Site menu above the h1 repeats every service name; the office's own services are under
  the "Surveying services" heading; the firm's site is the link with text "Website"; postcode and country are in
  `business:contact_data:*` meta tags.
- `rics_offices_sitemap.xml`: slice of https://www.ricsfirms.com/sitemap/offices/ (urlset, loc + priority 0.7, no
  lastmod; ~9,300 URLs live, 1.2 MB).
- `ukala_directory_p1.html`: https://www.ukala.org.uk/agent-search/ukala-agent-directory/ page 1 (10 agents A-Z;
  page links are href="#", filled by JavaScript). The live heading tag of each agent name is unknown: run
  `leadbot tools.dircheck --source ukala` to see the parsed cards.
