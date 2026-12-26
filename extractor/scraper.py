"""
LinkedIn Job Scraper Module
===========================
Fetches job postings from LinkedIn Guest API and parses HTML fragments.
"""

import re
import time
import random
import logging
from typing import Optional
from datetime import datetime, timezone
from urllib.parse import urlencode, urlparse, parse_qs

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


class LinkedInScraper:
    """
    Scrapes LinkedIn job postings via the Guest API.

    Attributes:
        base_url: LinkedIn Guest API endpoint
        user_agent: Browser user agent string
        min_delay: Minimum delay between requests
        max_delay: Maximum delay between requests
        max_retries: Maximum retry attempts
        retry_backoff: Exponential backoff multiplier
        timeout: Request timeout in seconds
        max_consecutive_failures: Circuit breaker threshold
    """

    BASE_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
    JOBS_PER_PAGE = 25

    def __init__(
        self,
        user_agent: str,
        min_delay: float = 4.0,
        max_delay: float = 9.0,
        max_retries: int = 3,
        retry_backoff: float = 2.0,
        timeout: int = 30,
        max_consecutive_failures: int = 5
    ):
        """Initialize the scraper with configuration."""
        self.user_agent = user_agent
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self.timeout = timeout
        self.max_consecutive_failures = max_consecutive_failures

        self._consecutive_failures = 0
        self._session = self._create_session()

    def _create_session(self) -> requests.Session:
        """Create a requests session with default headers."""
        session = requests.Session()
        session.headers.update({
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
            "Accept-Encoding": "gzip, deflate, br",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        })
        return session

    def _random_delay(self) -> None:
        """Apply a random delay between requests."""
        delay = random.uniform(self.min_delay, self.max_delay)
        logger.debug(f"Sleeping for {delay:.2f} seconds...")
        time.sleep(delay)

    def _build_url(self, keywords: str, location: str, start: int = 0, filters: Optional[dict] = None) -> str:
        """
        Build the LinkedIn Guest API URL with query parameters.

        Args:
            keywords: Job search keywords
            location: Job location
            start: Pagination offset (0, 25, 50, ...)

        Returns:
            Fully constructed URL string
        """
        params = {
            "keywords": keywords,
            "location": location,
            "start": start,
        }
        # Optional LinkedIn filters: f_TPR (time posted), f_JT (job type),
        # f_WT (workplace), f_E (experience level)
        for k, v in (filters or {}).items():
            if v:
                params[k] = v
        return f"{self.BASE_URL}?{urlencode(params)}"

    def _fetch_page(self, url: str) -> Optional[str]:
        """
        Fetch a single page with retry logic and exponential backoff.

        Args:
            url: URL to fetch

        Returns:
            HTML content or None on failure
        """
        for attempt in range(self.max_retries):
            try:
                response = self._session.get(url, timeout=self.timeout)

                if response.status_code == 200:
                    self._consecutive_failures = 0
                    return response.text

                elif response.status_code == 429:
                    logger.warning(f"Rate limited (429). Attempt {attempt + 1}/{self.max_retries}")
                    wait_time = self.retry_backoff ** (attempt + 1) * 10
                    logger.info(f"Waiting {wait_time:.0f} seconds before retry...")
                    time.sleep(wait_time)

                elif response.status_code == 403:
                    logger.error("Access forbidden (403). LinkedIn may have blocked the request.")
                    self._consecutive_failures += 1
                    return None

                else:
                    logger.warning(f"HTTP {response.status_code}. Attempt {attempt + 1}/{self.max_retries}")

            except requests.exceptions.Timeout:
                logger.warning(f"Request timeout. Attempt {attempt + 1}/{self.max_retries}")

            except requests.exceptions.RequestException as e:
                logger.warning(f"Request error: {e}. Attempt {attempt + 1}/{self.max_retries}")

            # Exponential backoff
            if attempt < self.max_retries - 1:
                wait_time = self.retry_backoff ** attempt
                time.sleep(wait_time)

        self._consecutive_failures += 1
        logger.error(f"Failed to fetch URL after {self.max_retries} attempts: {url}")
        return None

    def _extract_job_id(self, job_url: str) -> Optional[str]:
        """
        Extract job ID from LinkedIn job URL.

        Args:
            job_url: Full LinkedIn job URL

        Returns:
            Job ID string or None if not found
        """
        if not job_url:
            return None

        # Try to extract from URL path: /jobs/view/1234567890
        match = re.search(r'/jobs/view/(\d+)', job_url)
        if match:
            return match.group(1)

        # Try query parameter: ?currentJobId=1234567890
        parsed = urlparse(job_url)
        params = parse_qs(parsed.query)
        if 'currentJobId' in params:
            return params['currentJobId'][0]

        return None

    def _parse_jobs(self, html: str, search_keywords: str, search_location: str) -> list[dict]:
        """
        Parse job data from HTML fragment.

        Args:
            html: HTML content from LinkedIn API
            search_keywords: Keywords used in the search
            search_location: Location used in the search

        Returns:
            List of job dictionaries
        """
        jobs = []
        soup = BeautifulSoup(html, 'html.parser')

        # Find all job cards
        job_cards = soup.find_all('li')

        if not job_cards:
            logger.warning("No job cards found in HTML response")
            return jobs

        for card in job_cards:
            try:
                job = self._parse_job_card(card, search_keywords, search_location)
                if job:
                    jobs.append(job)
            except Exception as e:
                logger.debug(f"Error parsing job card: {e}")
                continue

        return jobs

    def _parse_job_card(self, card, search_keywords: str, search_location: str) -> Optional[dict]:
        """
        Parse a single job card element.

        Args:
            card: BeautifulSoup element for the job card
            search_keywords: Keywords used in the search
            search_location: Location used in the search

        Returns:
            Job dictionary or None if parsing fails
        """
        # Extract title
        title_elem = card.find('h3', class_='base-search-card__title')
        title = title_elem.get_text(strip=True) if title_elem else None

        if not title:
            return None

        # Extract company
        company_elem = card.find('h4', class_='base-search-card__subtitle')
        company = company_elem.get_text(strip=True) if company_elem else "Unknown"

        # Extract job URL
        link_elem = card.find('a', class_='base-card__full-link')
        job_url = link_elem.get('href', '').strip() if link_elem else None

        # Clean up URL (remove tracking parameters)
        if job_url:
            job_url = job_url.split('?')[0]

        # Extract location
        location_elem = card.find('span', class_='job-search-card__location')
        location = location_elem.get_text(strip=True) if location_elem else "Unknown"

        # Extract posted date (if available)
        time_elem = card.find('time')
        posted_date = None
        if time_elem:
            posted_date = time_elem.get('datetime', time_elem.get_text(strip=True))

        # Extract job ID
        job_id = self._extract_job_id(job_url)

        return {
            'job_title': title,
            'company_name': company,
            'job_location': location,
            'job_url': job_url,
            'job_id': job_id,
            'posted_date': posted_date,
            'search_keywords': search_keywords,
            'search_location': search_location,
            'date_scraped': datetime.now(timezone.utc).isoformat(),
        }

    def _is_circuit_breaker_triggered(self) -> bool:
        """Check if circuit breaker should stop scraping."""
        if self._consecutive_failures >= self.max_consecutive_failures:
            logger.error(
                f"Circuit breaker triggered: {self._consecutive_failures} consecutive failures. "
                "Stopping scraper."
            )
            return True
        return False

    def scrape_jobs(
        self,
        keywords: str,
        location: str,
        pages: int = 3,
        filters: Optional[dict] = None,
        should_stop=None,
        on_page=None,
    ) -> list[dict]:
        """
        Scrape multiple pages of job listings.

        Args:
            keywords: Search keywords
            location: Search location
            pages: Number of pages to scrape

        Returns:
            List of all scraped job dictionaries
        """
        all_jobs = []

        logger.info(f"Starting scrape: keywords='{keywords}', location='{location}', pages={pages}")

        for page in range(pages):
            # Check circuit breaker
            if self._is_circuit_breaker_triggered():
                break

            start = page * self.JOBS_PER_PAGE
            if should_stop and should_stop():
                break
            url = self._build_url(keywords, location, start, filters)

            logger.info(f"Fetching page {page + 1}/{pages} (start={start})")

            # Apply delay (except for first request)
            if page > 0:
                self._random_delay()

            html = self._fetch_page(url)

            if html is None:
                logger.warning(f"Failed to fetch page {page + 1}")
                continue

            if not html.strip():
                logger.info(f"Empty response on page {page + 1}. May have reached end of results.")
                break

            jobs = self._parse_jobs(html, keywords, location)

            if not jobs:
                logger.info(f"No jobs found on page {page + 1}. May have reached end of results.")
                break

            all_jobs.extend(jobs)
            logger.info(f"Parsed {len(jobs)} jobs from page {page + 1}")
            if on_page:
                on_page(page + 1, pages, len(all_jobs))

        logger.info(f"Scrape complete: {len(all_jobs)} total jobs collected")
        return all_jobs

    def scrape_multiple_searches(self, searches: list[dict]) -> list[dict]:
        """
        Run multiple search queries and combine results.

        Args:
            searches: List of search configs with 'keywords', 'location', 'pages'

        Returns:
            Combined list of all jobs from all searches
        """
        all_jobs = []

        for i, search in enumerate(searches, 1):
            logger.info(f"Running search {i}/{len(searches)}")

            keywords = search.get('keywords', '')
            location = search.get('location', '')
            pages = search.get('pages', 3)

            if not keywords:
                logger.warning(f"Search {i} has no keywords, skipping")
                continue

            jobs = self.scrape_jobs(keywords, location, pages)
            all_jobs.extend(jobs)

            # Add extra delay between different searches
            if i < len(searches):
                extra_delay = random.uniform(5, 10)
                logger.info(f"Waiting {extra_delay:.1f}s before next search...")
                time.sleep(extra_delay)

        return all_jobs

    def close(self) -> None:
        """Close the requests session."""
        self._session.close()
        logger.debug("Session closed")
