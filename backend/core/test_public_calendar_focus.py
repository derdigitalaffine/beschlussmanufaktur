from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from django.test import TestCase, override_settings
from django.urls import reverse

from .models import PortalConfiguration, PublicRecord


@override_settings(ROOT_URLCONF="core.test_public_portal", SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
class PublicCalendarFocusTests(TestCase):
    def setUp(self):
        self.org = uuid4()
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org)],
        )
        PublicRecord.objects.create(id=self.org, organization_id=self.org, kind="organization", title="Musterort")

    def get(self, url, params=None):
        return self.client.get(url, params or {}, HTTP_HOST="rat.example.org")

    def test_return_targets_remain_focusable_after_rescheduling_across_months(self):
        meeting = PublicRecord.objects.create(
            id=uuid4(), organization_id=self.org, kind="meeting", title="Mustersitzung",
            metadata={"starts_at": "2026-10-29T12:00:00Z", "ends_at": "2026-10-29T12:15:00Z"},
        )
        calendar = reverse("public_calendar_month")
        params = {"monat": "2026-10", "organisation": str(self.org)}
        detail = reverse("public_detail", args=[meeting.pk])
        source = self.get(calendar, params)
        self.assertContains(source, 'id="public-day-2026-10-29" tabindex="-1"', count=1)
        self.assertContains(source, 'id="public-month-heading" tabindex="-1"', count=1)
        return_params = {"kalendermonat": "2026-10", "kalenderorganisation": str(self.org)}
        self.assertContains(self.get(detail, return_params), "#public-day-2026-10-29")

        meeting.metadata = {"starts_at": "2026-11-02T12:00:00Z", "ends_at": "2026-11-02T12:15:00Z"}
        meeting.save(update_fields=["metadata"])
        return_link = f"{calendar}?{urlencode(params)}#public-month-heading"
        self.assertContains(self.get(detail, return_params), return_link.replace("&", "&amp;"))
        parsed = urlsplit(return_link)
        returned = self.get(parsed.path, parse_qs(parsed.query))
        self.assertContains(returned, 'id="public-month-heading" tabindex="-1"', count=1)
        self.assertNotContains(returned, meeting.title)
