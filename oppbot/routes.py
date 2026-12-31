"""The public publishing pages behind corporate landing pages in the registry."""

from urllib.parse import urlsplit, parse_qs, unquote
import re

TAL_BOARD = "/vx/lang-en-GB/mobile-0/brand-{}/candidate/jobboard/vacancy/{}/adv/"
MORGAN = "https://morganstanley.tal.net" + TAL_BOARD
FIDELITY = "https://fidelityinternational.tal.net" + TAL_BOARD

JPM_EVENTS = "https://www.jpmorganchase.com/services/json/v1/careers/gate/events.json"
STRIPE_BOARD = "https://boards-api.greenhouse.io/v1/boards/stripe/jobs"
KPMG_BOARD = "https://careers.kpmg.com.sg/sitemap.xml"

HACKROLL = "https://hacknroll.org/"
GOVTECH_INTERNS = "https://www.tech.gov.sg/careers/students-and-graduates/internships"
ARIA = "https://www.a-star.edu.sg/scholarships/student-awards/astar-research-internship-award-(ARIA)"
GIC_EVENTS = "https://gic.careers/event-sitemap.xml"
CFG = "https://www.nus.edu.sg/cfg/events"
CFG_FEED = "https://www.nus.edu.sg/cfg/calendar/events"
TEMASEK = "https://jobs.temasek.com.sg/search?q=intern"
UBS_EVENTS = "https://www.ubs.com/global/en/careers/early-careers/events.html"
TRACKER_SG = "https://raw.githubusercontent.com/dreamworkhq/Tech-Internships-2027/main/international/singapore.md"
QC_STUDENTS = "https://quantchallenges.com/challenges/students"
QC_FEED = "https://quantchallenges.com/challenges/feed.xml"
GOV_JOBS = "https://jobs.careers.gov.sg/"
FINANCE_NOTIFY = {
    "https://notify.careers/companies/goldman-sachs/internships",
    "https://notify.careers/companies/visa/internships",
    "https://notify.careers/internships/finance/singapore",
}
PWC_NOTIFY = "https://notify.careers/companies/pwc/internships"
PWC_BOARD = "https://pwc.wd3.myworkdayjobs.com/Global_Campus_Careers/siteMap.xml"
ML_CONTESTS = "https://mlcontests.com/"
PAYMENTS_TRACKER = "https://raw.githubusercontent.com/notify-careers/summer-2027-tech-internships-international/main/README.md"
HSBC = "https://www.hsbc.com/careers/students-and-graduates/find-a-programme"
SFA = "https://singaporefintech.org/event"
CFA = "https://cfasocietysingapore.org/event/events-calendar"
IDS = "https://ids.nus.edu.sg/nus-data-science-seminars.html"
# A second published copy of a specific Workday requisition. Only use the
# application deadline as negative evidence for the same campus posting.
LEADERS_ARCHIVE = "https://notify.careers/postings/a2eb58f1-5cff-4cda-9b2a-a4c7b5e0e2c4"
EARLY = "https://raw.githubusercontent.com/cjxsez/underclassmen-opportunities/main/README.md"
HRT_JOB = "https://boards-api.greenhouse.io/v1/boards/wehrtyou/jobs/"
BOFA = "bankcampuscareers.tal.net"
PUBLISHING_PAGES = {
    "https://cfasocietysingapore.org/": CFA,
    "https://www.hsbc.com/careers/students-and-graduates": HSBC,
    "https://www.hudsonrivertrading.com/student-opportunities": EARLY,
    "https://github.com/dreamworkhq/Tech-Internships-2027/blob/main/international/singapore.md": TRACKER_SG,
    "https://www.ubs.com/global/en/careers/early-careers.html": UBS_EVENTS,
    "https://www.nium.com/careers": "https://jobs.lever.co/nium",
    "https://www.squarepoint-capital.com/open-opportunities": "https://job-boards.greenhouse.io/squarepointcapital",
    "https://www.kaggle.com/competitions": ML_CONTESTS,
    "https://www.pwc.com/sg/en/careers/university-internships.html": PWC_BOARD,
    "https://www.tech.gov.sg/careers": GOVTECH_INTERNS,
    "https://www.a-star.edu.sg/scholarships/home/student-awards/astar-research-internship-award-%28ARIA%29": ARIA,
    "https://hackandroll.nushackers.org/": HACKROLL,
    "https://www.jpmorganchase.com/careers/events": JPM_EVENTS,
    "https://www.jumptrading.com/careers": "https://job-boards.greenhouse.io/jumptrading",
    "https://www.flowtraders.com/careers": "https://job-boards.greenhouse.io/flowtraders",
    "https://stripe.com/careers/search": STRIPE_BOARD,
    "https://kpmg.com/sg/en/careers/internship.html": KPMG_BOARD,
    "https://www.hudsonrivertrading.com/careers": "https://job-boards.greenhouse.io/wehrtyou",
    "https://www.apple.com/careers/sg/work-at-apple/students.html": "https://jobs.apple.com/en-sg/search?location=singapore-SGP&team=internships-STDNT-INTRN",
    "https://www.sc.com/en/global-careers/early-careers": "https://jobs.standardchartered.com/sitemap.xml",
    "https://www.gic.com.sg/events": GIC_EVENTS,
    "https://www.morganstanley.com/careers/events-aggregate": MORGAN.format(2, 2),
    "https://www.morganstanley.com/people-opportunities/students-graduates": MORGAN.format(
        2, 1
    ),
    "https://www.fidelityinternational.com/careers": FIDELITY.format(5, 1),
    "https://www.blackstone.com/careers/students": "https://blackstone.wd1.myworkdayjobs.com/Blackstone_Campus_Careers/siteMap.xml",
    "https://www.visa.com.sg/careers.html": "https://visa.wd5.myworkdayjobs.com/Visa_Early_Careers/siteMap.xml",
    "https://www.qube-rt.com/careers": "https://job-boards.greenhouse.io/quberesearchandtechnologies",
    "https://www.thunes.com/life-at-thunes": "https://job-boards.greenhouse.io/thunes",
    "https://www.temasek.com.sg/en/about-us/careers": TEMASEK,
    "https://www.csit.gov.sg/join-us/internships": "https://jobs.lever.co/csit",
    "https://lorong.ai/events.html": "https://luma.com/lorong-ai",
}

RETIRED_HOSTS = {"nusinvest.com", "www.nusinvest.com"}


def listing_link(root, url):
    """Apply the same publisher boundaries to saved and newly found links."""
    start, child = urlsplit(root), urlsplit(url)
    if url == root:
        return True
    same = start.hostname == child.hostname
    path = child.path
    if root in (
        JPM_EVENTS,
        "https://job-boards.greenhouse.io/jumptrading",
        "https://job-boards.greenhouse.io/flowtraders",
    ):
        # Complete datasets with embedded descriptions. Supersede old menu links.
        return False
    if start.hostname == "www.goldmansachs.com":
        return (
            same
            and path.startswith("/careers/students/")
            and any(
                slug in path for slug in ("asia-possibilities", "engineering-academy")
            )
        )
    if root == PAYMENTS_TRACKER:
        return bool(
            re.fullmatch(r"https://(?:joinbytedance|lifeattiktok)\.com/search/\d+", url)
        )
    if root == EARLY:
        return url.startswith(HRT_JOB) and url[len(HRT_JOB) :].isdecimal()
    if root == CFA:
        return False
    if root == HSBC:
        return (
            child.netloc == "apply.careers.hsbc.com"
            and child.scheme == "https"
            and bool(re.fullmatch(r"/emergingtalent/job/Singapore-[^/]+/\d+/?", path))
        )
    if root == SFA:
        return same and bool(re.fullmatch(r"/event/[^/]+/?", path))
    if start.hostname == BOFA:
        return same and ("/opp/" in path or "/jobboard/vacancy/" in path)
    if root == GIC_EVENTS:
        return same and path.startswith("/events/") and bool(path.strip("/").count("/"))
    if root == TEMASEK:
        q = parse_qs(child.query)
        if path.rstrip("/") == "/search":
            return (
                same
                and q.get("q") == ["intern"]
                and q.get("startrow", ["0"])[0].isdecimal()
                and set(q) <= {"q", "startrow"}
            )
        return (
            same
            and bool(re.fullmatch(r"/job/[^/]+/\d+/?", path))
            and bool(re.search(r"\bintern(?:ship|s)?\b", unquote(path), re.I))
        )
    if start.hostname in ("offcycle.net", "www.offcycle.net"):
        from .finance import offcycle_detail

        return offcycle_detail(url)
    if (
        root in (UBS_EVENTS, GOV_JOBS)
        or root == "https://job-boards.greenhouse.io/squarepointcapital"
        or start.hostname == "jobs.lever.co"
        and start.path == "/nium"
    ):
        return False
    if root == TRACKER_SG:
        return bool(
            re.fullmatch(r"https://www\.dreamworkhq\.com/job/[a-f0-9-]{36}", url)
        )
    if root in (QC_FEED, QC_STUDENTS):
        return same and path.startswith("/challenges/") and "-qc-" in path
    if root == PWC_NOTIFY or root in FINANCE_NOTIFY:
        return same and bool(re.fullmatch(r"/postings/[a-f0-9-]+", path))
    if root == CFG:
        # An old queue can outlive its pack membership. Keep the same
        # campus boundary for resumed links and manually added calendars.
        from .source_policy import listing_page

        return listing_page(root, url)
    if start.hostname and start.hostname.endswith(".myworkdayjobs.com"):
        return same and "/job/" in path
    if root == ARIA:
        return child.hostname == "careers.a-star.edu.sg" and path.startswith("/job/")
    if root == GOVTECH_INTERNS:
        return False
    if root == HACKROLL:
        return False
    if root == "https://www.nushackers.org/":
        return same and ("/friday-hacks-" in path or "/hackerschool-" in path)
    if root == STRIPE_BOARD:
        return (
            child.hostname == "stripe.com"
            and path.startswith("/careers/listing/")
            and path.split("/")[-1].isdigit()
        )
    if root == KPMG_BOARD:
        return same and path.startswith("/job/")
    if start.hostname == "careers.sgx.com" and start.path.startswith("/go/"):
        return same and (
            path.startswith("/job/") or path.rstrip("/") == start.path.rstrip("/")
        )
    if root == "https://angelhack.com/events":
        return same and (
            path.startswith(("/event/", "/events/page/")) or path == "/events"
        )
    if start.hostname == "www.eventbrite.sg" and start.path.startswith("/d/"):
        return (
            child.hostname in ("www.eventbrite.sg", "www.eventbrite.com")
            and path.startswith("/e/")
        ) or (same and path.rstrip("/") == start.path.rstrip("/"))
    if root == "https://wellfound.com/location/singapore":
        return same and (path.startswith("/jobs/") or path == start.path)
    return True
