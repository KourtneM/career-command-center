from services.gmail_sync import classify_email


def test_classify_email_statuses():
    assert classify_email("Thank you for applying to GitLab", "We received your application.") == "applied"
    assert classify_email("Next steps: Technical Assessment", "We would love to schedule an interview.") == "interviewing"
    assert classify_email("Update on your application", "Unfortunately we are not moving forward.") == "closed"
    assert classify_email("Formal Offer Letter", "We are pleased to offer you the role.") == "offer"
    assert classify_email("Weekly Newsletter", "Check out our latest blog post.") is None
