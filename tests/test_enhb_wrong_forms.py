"""ENH-B 17 Dec - the forms lane and the wrong kind of form (Ray's sales@ inbox 16 Dec + live data since BUG1):

1) a QUOTE REQUEST FOR THE FIRM'S OWN SERVICES is a request for something real and is never filled (live #608
   noorfire.co.uk/quote: 'Building type' + 'Services required'; #963 hertscompliance.co.uk/quote: 'Service Required'
   + 'Approximate Number of Items'). Only when plainly that: a quote page / quote heading AND a job-detail question.
   A contact form that merely mentions quotes, or 'Get a quote' over name / email / message only, is still used.
2) a <select>'s OPTIONS are not its question (live: 8 of 25 'booking' skips since BUG1 were general contact forms -
   'WHO CAN HELP? General enquiry Sales Lettings ...', 'ENQUIRY TYPE General enquiry Property enquiry ...'): the bot
   picks the General / Other option there, so the form is used. A list of nothing but bookings / client requests
   ('Book a viewing / Prices and availability / Reservations') still makes it a booking form.
Fake forms only: nothing leaves the machine."""
import pytest

from leadbot.forms.inspect import _question, booking_form, pick_form, quote_form


def _f(heading="", text="", fields=(), action=""):
    return {"heading": heading, "text": text, "fields": list(fields), "vis": True, "id": "", "cls": "", "action": action}


def _fld(label, typ="text", req=False, group="", name=""):
    return {"label": label, "type": typ, "req": req, "vis": True, "name": name, "id": "", "ph": "", "group": group,
            "tag": "textarea" if typ == "textarea" else "input"}


def _sel(question, options, req=True):
    """A <select> inside its <label>: the label reads the question followed by every option (as the browser sees it)."""
    return {"label": " ".join([question, *options]), "type": "select-one", "tag": "select", "req": req, "vis": True,
            "name": "", "id": "", "ph": "", "group": "", "options": [{"v": str(i), "t": o} for i, o in enumerate(options)]}


NAME_EMAIL = [_fld("Name", req=True), _fld("Email", "email", True), _fld("Message", "textarea")]


# ---------------------------------------------------------------- 1) quote requests for their own services
@pytest.mark.parametrize("form,url", [
    (_f("Get a Quote", "Name Email Building type Services required",
        NAME_EMAIL + [_fld("Office", "radio", True, group="Building type"),
                      _fld("Fire risk assessment", "checkbox", True, group="Services required")]),
     "https://fire.example.co.uk/quote"),                                                        # live #608 shape
    (_f("Contact", "Name Postcode Service Required Approximate Number of Items",
        NAME_EMAIL + [_sel("Service Required *", ["Please choose", "EICR", "PAT testing"]),
                      _sel("Approximate Number of Items *", ["1-10", "11-50"])]),
     "https://compliance.example.co.uk/quote"),                                                  # live #963 shape
    (_f("Request a free quote", "Name Email Type of property Number of floors",
        NAME_EMAIL + [_fld("Type of property", req=True), _fld("Number of floors")]), "https://x.example.co.uk/contact"),
    (_f("Contact", "Name Email", NAME_EMAIL + [_fld("Services you require", "checkbox", group="Which services?")]),
     "https://x.example.co.uk/get-a-quote/"),
    (_f("Contact", "Name Email", NAME_EMAIL + [_fld("Floor area (sq ft)")], action="/request-a-quote.php"), None),
])
def test_a_quote_request_for_their_own_services_is_never_filled(form, url):
    why = booking_form(form, url)
    assert why and why.startswith("a quote request for their own services"), why
    assert quote_form(form, url)


@pytest.mark.parametrize("form,url", [
    (_f("Contact us", "Name Email Request a quote Message", NAME_EMAIL), "https://x.example.co.uk/contact"),   # BUG1 test
    (_f("Get a quote", "Name Email Phone Message", NAME_EMAIL), "https://x.example.co.uk/quote"),   # no job details
    (_f("Contact us", "Name Email Type of property", NAME_EMAIL + [_fld("Type of property")]),
     "https://x.example.co.uk/contact"),                                    # job detail, but no quote page / heading
    (_f("Quotes from our clients", "Name Email Message", NAME_EMAIL), "https://x.example.co.uk/testimonials"),
    (_f("Contact", "Name Email Message", NAME_EMAIL), "https://x.example.co.uk/quoted-companies/contact"),
])
def test_contact_forms_that_mention_quotes_are_still_used(form, url):
    assert booking_form(form, url) is None, booking_form(form, url)


def test_pick_form_prefers_the_contact_form_over_a_quote_form():
    quote = _f("Request a free quote", "Name Email Service required",
               NAME_EMAIL + [_sel("Service required", ["Fire risk assessment", "Fire alarm"])])
    gen = _f("General enquiries", "Name Email Message Send", NAME_EMAIL)
    assert pick_form([quote, gen]) is gen and pick_form([gen, quote]) is gen


# ---------------------------------------------------------------- 2) a select's options are not its question
@pytest.mark.parametrize("sel", [
    _sel("SUBJECT", ["General enquiry", "Property to rent", "Book a viewing", "Valuation"]),
    _sel("WHO CAN HELP?", ["General enquiry", "Sales", "Lettings", "Landlords", "Commercial", "Book a valuation"]),
    _sel("ENQUIRY TYPE", ["General enquiry", "Property enquiry", "Inspection request", "Selling a property",
                          "Arrange a viewing"], req=False),
    _sel("How can we help?", ["General Enquiry", "Lettings", "Viewing request"]),
    _sel("Service", ["Buying", "Selling", "Lettings", "Valuation", "Other enquiry"]),
])
def test_a_general_contact_form_with_a_booking_option_in_its_list_is_used(sel):
    form = _f("Contact us", "Name Email Message Send", NAME_EMAIL + [sel])
    assert booking_form(form) is None, booking_form(form)


@pytest.mark.parametrize("sel", [
    _sel("What can we help with?", ["Please choose…", "Book a viewing", "Prices and availability", "Reservations"],
         req=False),                                                            # live #453 shape: a buyer's form
    _sel("Service", ["Buying", "Selling", "Lettings", "Valuation"]),             # no General / Other: still a booking
    _sel("Preferred viewing date", ["Monday", "Tuesday"]),                      # the QUESTION is a booking one
    _sel("Service required", ["Please choose…", "Residential Survey", "Residential Valuation", "Commercial Survey"],
         req=False),
])
def test_a_list_of_nothing_but_bookings_still_makes_a_booking_form(sel):
    form = _f("Contact us", "Name Email Message Send", NAME_EMAIL + [sel])
    assert booking_form(form), sel["label"]


def test_the_question_is_the_label_without_its_options():
    assert _question(_sel("WHO CAN HELP?", ["General enquiry", "Sales", "Lettings"])) == "WHO CAN HELP?"
    assert _question(_fld("Office", "radio", group="Building type")) == "Building type"
    assert _question(_fld("Your message", "textarea")) == "Your message"


def test_a_quote_page_link_comes_after_the_contact_page_and_never_as_an_alternative():
    from leadbot.forms.inspect import _contact_links
    info = {"links": [("https://x.example.co.uk/get-a-quote/", "Contact us for a quote"),
                      ("https://x.example.co.uk/contact-us/", "Contact us for a free quote"),
                      ("https://x.example.co.uk/enquire/quote", "Enquire")]}
    assert _contact_links(info, "https://x.example.co.uk/") == [
        "https://x.example.co.uk/contact-us/", "https://x.example.co.uk/get-a-quote/", "https://x.example.co.uk/enquire/quote"]
    assert _contact_links(info, "https://x.example.co.uk/", skip_wrong=True) == ["https://x.example.co.uk/contact-us/"]


def test_the_proof_audit_flags_a_quote_page_send():
    from leadbot.forms.proof_audit import _wrong
    assert _wrong("https://fire.example.co.uk/quote", "{}").startswith("address looks special-purpose")
    assert _wrong("https://fire.example.co.uk/contact", "{}") is None


def test_a_hosted_intake_form_that_requires_the_job_from_a_fixed_list_is_a_service_request():
    care = _f("Contact", "Name Email Type of service", NAME_EMAIL + [_sel("Type of service *", ["Home care", "Live-in care"])],
              action="https://submit.jotform.com/submit/123/")
    assert booking_form(care, "https://carers.example.co.uk/contact/").startswith("a service request form")
    with_other = _f("Contact", "Name Email", NAME_EMAIL + [_sel("Type of service *", ["Home care", "Other"])],
                    action="https://submit.jotform.com/submit/123/")
    assert booking_form(with_other, "https://carers.example.co.uk/contact/") is None      # 'Other' is chosen instead
    own = _f("Contact", "Name Email", NAME_EMAIL + [_sel("Type of service *", ["Home care", "Live-in care"])])
    assert booking_form(own, "https://carers.example.co.uk/contact/") is None              # their own form: Ray's 15 Dec rule


def test_the_switch_puts_quote_forms_back(monkeypatch):
    import leadbot.forms.inspect as I
    form = _f("Get a Quote", "Name Email", NAME_EMAIL + [_fld("Office", "radio", True, group="Building type")])
    assert booking_form(form, "https://x.example.co.uk/quote")
    monkeypatch.setattr(I, "QUOTE_REQUESTS_ARE_REQUESTS", False)
    assert booking_form(form, "https://x.example.co.uk/quote") is None


def test_a_topic_list_whose_first_option_repeats_the_question_and_offers_a_call_back_is_used():
    """The CI fixture blockers.html?p=topic_native (Brecker Grossmith 04:50): 'What would you like to speak about?'
    as its own first option, then Arranging a viewing / Valuation / Lettings / Request a call back."""
    opts = ["What would you like to speak about?", "Arranging a viewing", "Valuation", "Lettings", "Request a call back"]
    sel = {**_sel("What would you like to speak about?", opts), "label": "What would you like to speak about?"}
    assert _question(sel) == "What would you like to speak about?"
    assert booking_form(_f("Contact us", "Name Email Message", NAME_EMAIL + [sel])) is None
    sel2 = _sel("What would you like to speak about?", opts)          # label wrapping the select: same answer
    assert _question(sel2) == "What would you like to speak about?"
    assert booking_form(_f("Contact us", "Name Email Message", NAME_EMAIL + [sel2])) is None


# ---------------------------------------------------------------- ENH-B2 17 Dec: a Subject box's examples aren't a booking
def test_subject_box_with_booking_examples_in_its_placeholder_is_no_booking_form():
    # live claughtons.net 17 Dec 00:06: skipped as 'a booking form (it asks 'Subject *')'
    subj = {**_fld("Subject *", req=True), "ph": "e.g. Property valuation, viewing or general enquiry"}
    msg = {**_fld("Message *", "textarea", req=True), "ph": "Book a viewing or ask us anything"}
    form = _f("Get in touch", fields=[_fld("Full Name *", req=True), _fld("Email Address *", "email", req=True),
                                      subj, msg])
    assert booking_form(form, "https://example.test/contact") is None, booking_form(form)
    # a box whose OWN question is a booking one still is
    when = {**_fld("Preferred viewing date *", req=True), "ph": "dd/mm/yyyy"}
    assert booking_form(_f("Get in touch", fields=[_fld("Name *", req=True), when]))
    # and a non-free-text box keeps reading its placeholder
    addr = {**_fld("Property *", req=True), "ph": "Address of the property to value (valuation)"}
    assert booking_form(_f("Get in touch", fields=[_fld("Name *", req=True), addr]))
