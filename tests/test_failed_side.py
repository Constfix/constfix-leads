"""Ray (16 Dec): the red 'failed' count shows only what the bot got wrong; their-side failures are counted apart."""
from leadbot.proof_words import side


def test_their_side_reasons():
    for r in ("the site's own email is broken – they never got it (Contact Form 7: mail_failed)",
              "error or validation message: 'Message could not be sent. PHPMailer Error: SMTP Error: Could not authenticate.'",
              "the site said no: 'Email sending is not configured.'",
              "the site's server refused it (HTTP 403)", "the site's server refused it (HTTP 404)",
              "error or validation message: 'Verification Please confirm you're human.'",
              "this form only opens an email program; nothing goes to their server",
              "the site's server refused it (Contact Form 7, HTTP 403)"):
        assert side(r) == "theirs", r


def test_our_side_reasons():
    for r in ("browser validation stopped the form: Full Name* ('Please fill out this field.')",
              "error or validation message: 'This field is required'",
              "no confirmation and the form is unchanged",
              "not sent: TimeoutError: Locator.fill: Timeout 15000ms exceeded.",
              "error or validation message: 'Please select an interest'", None, ""):
        assert side(r) == "ours", r
