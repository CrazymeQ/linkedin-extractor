"""
Job Enrichment Module
=====================
Extracts recruiter/HR contact info and job description from LinkedIn job pages.

SAFETY NOTES:
- Only extracts publicly visible information from LinkedIn Guest pages
- Does not scrape private profiles
- All fields are nullable
- Uses concurrent requests (5 threads) for speed
"""

import re
import time
import logging
from typing import Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# Default concurrency settings
DEFAULT_WORKERS = 3  # Reduced to avoid rate limiting
BATCH_DELAY = 2.0  # Delay between batches
REQUEST_DELAY = 1.5  # Delay between individual requests


class JobEnricher:
    """
    Enriches job data with recruiter contact and job description.
    Uses concurrent requests for speed.

    Attributes:
        user_agent: Browser user agent string
        timeout: Request timeout in seconds
        enabled: Whether enrichment is enabled
        max_workers: Number of concurrent threads
    """

    def __init__(
        self,
        user_agent: str,
        timeout: int = 30,
        enabled: bool = True,
        max_workers: int = DEFAULT_WORKERS,
        **kwargs  # Accept legacy params for compatibility
    ):
        """Initialize the enricher."""
        self.user_agent = user_agent
        self.timeout = timeout
        self.enabled = enabled
        self.max_workers = max_workers

        self._session = self._create_session()

    def _create_session(self) -> requests.Session:
        """Create a requests session with default headers."""
        session = requests.Session()
        session.headers.update({
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
        })
        return session

    def fetch_job_page(self, job_url: str, retries: int = 2) -> Optional[str]:
        """Fetch the job detail page HTML with retry on rate limit."""
        if not job_url:
            return None

        for attempt in range(retries + 1):
            try:
                response = self._session.get(job_url, timeout=self.timeout)
                if response.status_code == 200:
                    return response.text
                elif response.status_code == 429:
                    if attempt < retries:
                        wait = (attempt + 1) * 5  # 5s, 10s backoff
                        logger.debug(f"Rate limited, waiting {wait}s...")
                        time.sleep(wait)
                        continue
                    logger.warning(f"Rate limited on {job_url}")
                    return None
                else:
                    logger.debug(f"Failed to fetch job page: HTTP {response.status_code}")
                    return None

            except requests.exceptions.RequestException as e:
                logger.debug(f"Error fetching job page: {e}")
                if attempt < retries:
                    time.sleep(2)
                    continue
                return None

        return None

    def extract_job_details(self, html: str) -> dict:
        """
        Extract recruiter contact and job description from HTML.

        Returns:
            Dict with 'recruiter_contact' and 'job_description' keys
        """
        result = {
            'recruiter_contact': None,
            'job_description': None,
        }

        if not html:
            return result

        soup = BeautifulSoup(html, 'html.parser')

        # Extract recruiter contact
        result['recruiter_contact'] = self._extract_recruiter(soup)

        # Extract job description
        result['job_description'] = self._extract_job_description(soup)

        return result

    def _extract_recruiter(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract recruiter/HR contact from page."""
        # Method 1: Look for "message the recruiter" section (most reliable)
        msg_recruiter = soup.find('a', class_=re.compile(r'message.*recruiter', re.I))
        if msg_recruiter:
            aria_label = msg_recruiter.get('aria-label', '')
            # Extract name from "Message John Doe" format
            if aria_label.startswith('Message '):
                name = aria_label.replace('Message ', '').strip()
                if name:
                    return name

        # Method 2: Look for hiring team sections
        hiring_section_patterns = [
            'hiring-team',
            'meet-the-team',
            'posted-by',
            'recruiter-info',
            'job-poster',
            'hirer-card',
            'message-the-recruiter',
        ]

        for pattern in hiring_section_patterns:
            section = soup.find(class_=re.compile(pattern, re.I))
            if section:
                links = section.find_all('a', href=re.compile(r'/in/'))
                for link in links:
                    name = link.get_text(strip=True)
                    if name:
                        return name

        # Method 3: Look for any profile link with base-card
        profile_card = soup.find('a', class_=re.compile(r'base-card.*full-link', re.I), href=re.compile(r'/in/'))
        if profile_card:
            # Try to get name from sr-only span
            sr_span = profile_card.find('span', class_='sr-only')
            if sr_span:
                name = sr_span.get_text(strip=True)
                if name:
                    return name

        return None

    def _extract_job_description(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract job description text from page."""
        # Common class patterns for job description
        desc_patterns = [
            'description__text',
            'show-more-less-html__markup',
            'job-description',
            'description-content',
            'job-details',
        ]

        for pattern in desc_patterns:
            desc_elem = soup.find(class_=re.compile(pattern, re.I))
            if desc_elem:
                # Get text and clean it up
                text = desc_elem.get_text(separator='\n', strip=True)
                if text and len(text) > 50:  # Ensure it's actual content
                    # Limit length to avoid huge cells
                    return text[:5000] if len(text) > 5000 else text

        # Fallback: look for div with job description
        desc_div = soup.find('div', {'class': re.compile(r'description', re.I)})
        if desc_div:
            text = desc_div.get_text(separator='\n', strip=True)
            if text and len(text) > 50:
                return text[:5000] if len(text) > 5000 else text

        return None

    def _enrich_single_job(self, job: dict) -> dict:
        """Enrich a single job (used by thread pool)."""
        # Small random delay to stagger requests
        time.sleep(REQUEST_DELAY + (hash(job.get('job_url', '')) % 100) / 100)

        enriched_job = job.copy()
        html = self.fetch_job_page(job.get('job_url', ''))
        details = self.extract_job_details(html)
        enriched_job.update(details)
        return enriched_job

    def enrich_jobs(
        self,
        jobs: list[dict],
        fetch_details: bool = True,
        max_jobs: int = 0,
        progress_callback=None
    ) -> list[dict]:
        """
        Enrich jobs with recruiter contact and job description.
        Uses concurrent requests (5 threads) for speed.

        Args:
            jobs: List of job dictionaries from scraper
            fetch_details: Whether to fetch job detail pages
            max_jobs: Maximum jobs to enrich (0 = all)
            progress_callback: Optional callback for progress updates

        Returns:
            Enriched job list with recruiter_contact and job_description
        """
        if not self.enabled or not fetch_details:
            logger.info("Enrichment disabled, returning jobs as-is")
            return self._add_empty_fields(jobs)

        total = len(jobs) if max_jobs == 0 else min(max_jobs, len(jobs))
        jobs_to_enrich = jobs[:total]

        logger.info(f"Starting concurrent enrichment for {total} jobs ({self.max_workers} threads)")

        enriched = []
        completed = 0

        # Process jobs concurrently
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            # Submit all jobs
            future_to_job = {
                executor.submit(self._enrich_single_job, job): i
                for i, job in enumerate(jobs_to_enrich)
            }

            # Collect results as they complete
            for future in as_completed(future_to_job):
                try:
                    enriched_job = future.result()
                    enriched.append(enriched_job)
                    completed += 1

                    if progress_callback:
                        progress_callback(completed, total)

                    if enriched_job.get('recruiter_contact'):
                        logger.debug(f"Found recruiter: {enriched_job['recruiter_contact']}")

                except Exception as e:
                    logger.error(f"Error enriching job: {e}")
                    # Add job with empty fields on error
                    idx = future_to_job[future]
                    enriched_job = jobs_to_enrich[idx].copy()
                    enriched_job['recruiter_contact'] = None
                    enriched_job['job_description'] = None
                    enriched.append(enriched_job)
                    completed += 1

                # Small delay between batches to avoid rate limiting
                if completed % self.max_workers == 0 and completed < total:
                    time.sleep(BATCH_DELAY)

        # Add remaining jobs without enrichment
        for job in jobs[total:]:
            enriched_job = job.copy()
            enriched_job['recruiter_contact'] = None
            enriched_job['job_description'] = None
            enriched.append(enriched_job)

        logger.info(f"Enrichment complete: {len(enriched)} jobs, "
                   f"{sum(1 for j in enriched if j.get('recruiter_contact'))} recruiters found")
        return enriched

    def _add_empty_fields(self, jobs: list[dict]) -> list[dict]:
        """Add empty enrichment fields to jobs."""
        enriched = []
        for job in jobs:
            enriched_job = job.copy()
            enriched_job['recruiter_contact'] = None
            enriched_job['job_description'] = None
            enriched.append(enriched_job)
        return enriched

    def close(self) -> None:
        """Close the session."""
        self._session.close()


def quick_enrich_jobs(jobs: list[dict]) -> list[dict]:
    """
    Quick enrichment without fetching job pages.
    Recruiter/description requires --enrich flag (page fetch).

    Args:
        jobs: List of job dictionaries

    Returns:
        Jobs with empty enrichment fields
    """
    enriched = []
    for job in jobs:
        enriched_job = job.copy()
        enriched_job['recruiter_contact'] = None
        enriched_job['job_description'] = None
        enriched.append(enriched_job)

    return enriched
