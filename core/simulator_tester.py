"""
Simulator Tester Module
Handles simulation submission and monitoring
"""

import logging
import requests
import time
import threading
from typing import Dict, Optional, List, Callable, Any, Mapping
from dataclasses import dataclass, field
from concurrent.futures import Future, ThreadPoolExecutor

logger = logging.getLogger(__name__)

try:
    from .credential_manager import AuthInteractionRequired, raise_for_auth_interaction
    from .worldquant.rate_limit import GLOBAL_RATE_LIMIT_STORE, retry_after_seconds
    from .worldquant.capability_profile import POLL_INTERVAL_FALLBACK_SECONDS
    from .governance.errors import GovernanceError
    from .simulation import status_map
    from .simulation.parent_poller import next_interval
except ImportError:  # top-level ``core`` launch mode
    from core.credential_manager import AuthInteractionRequired, raise_for_auth_interaction
    from core.worldquant.rate_limit import GLOBAL_RATE_LIMIT_STORE, retry_after_seconds
    from core.worldquant.capability_profile import POLL_INTERVAL_FALLBACK_SECONDS
    from core.governance.errors import GovernanceError
    from core.simulation import status_map
    from core.simulation.parent_poller import next_interval


#: Status words this module accepted before B7 that the platform's documented
#: eight (`2.md:4830`) do not contain. They are kept rather than deleted because
#: the legacy monitor is what the existing UI polls with, and a word this file
#: has always tolerated becoming an "unknown status" would be a behaviour
#: regression dressed up as a correctness fix. They are *translated* into the
#: real vocabulary instead: everything here is pre-terminal, which is the only
#: claim any of them was ever making.
_LEGACY_PENDING_STATUSES = frozenset({"PENDING", "CREATED", "SUBMITTED", "QUEUED"})
_LEGACY_RUNNING_STATUSES = frozenset({"RUNNING", "IN_PROGRESS", "PROCESSING"})
#: `FAILED` is this module's own historical spelling of the platform's `FAIL`.
_LEGACY_FAILURE_STATUSES = frozenset({"FAILED"})


@dataclass(frozen=True)
class StatusReading:
    """What one `status` string from `GET /simulations/<id>` actually licenses.

    A named tuple of decisions rather than a status string, because the four
    questions the monitor asks — is this over, did it succeed, is there an alpha
    to fetch, do I recognise this at all — used to be answered by string
    comparison at four different places in one loop, and the four disagreed. In
    particular `WARNING` compared equal to nothing, so it fell through to the
    "unknown status, estimate based on time" branch and the monitor waited out
    `max_wait_time` on a simulation that had already produced an alpha
    (`2.md:4833`: `WARNING` is terminal and carries one).

    ``known`` is `False` only for a status neither the platform's eight nor this
    module's legacy synonyms contain. That case stays pre-terminal on purpose:
    §1.4's conservative branch is to keep waiting and let the timeout speak,
    because guessing "terminal" on an unrecognised word discards a simulation
    that may still be running.
    """

    name: str
    terminal: bool
    success: bool
    carries_alpha: bool
    known: bool
    warning: bool = False


def read_status(raw: Any) -> StatusReading:
    """Translate a platform (or legacy) status word into a :class:`StatusReading`.

    Pure, and module-level rather than a method, so the eight-status table can be
    tested without a session, a progress URL, or a clock.
    """
    text = str(raw or "").strip().upper()
    if text in _LEGACY_PENDING_STATUSES or text in _LEGACY_RUNNING_STATUSES:
        return StatusReading(text, terminal=False, success=False, carries_alpha=False, known=True)
    if text in _LEGACY_FAILURE_STATUSES:
        return StatusReading(text, terminal=True, success=False, carries_alpha=False, known=True)
    if not status_map.is_known(text):
        return StatusReading(
            text or "UNKNOWN", terminal=False, success=False, carries_alpha=False, known=False
        )
    status = status_map.map_status(text)
    return StatusReading(
        status,
        terminal=status_map.is_terminal(status),
        success=status_map.is_success(status),
        carries_alpha=status_map.carries_alpha(status),
        known=True,
        warning=status_map.is_warning(status),
    )


@dataclass
class SimulationSettings:
    """Configuration for simulation parameters
    
    All alphas are risk neutralized (neutralization is never "NONE")
    """
    region: str = "USA"
    universe: str = "TOP3000"
    instrumentType: str = "EQUITY"
    delay: int = 1
    decay: int = 0
    neutralization: str = "INDUSTRY"  # Always risk neutralized, never "NONE"
    truncation: float = 0.08
    pasteurization: str = "ON"
    unitHandling: str = "VERIFY"
    nanHandling: str = "OFF"
    maxTrade: str = "OFF"
    language: str = "FASTEXPR"
    visualization: bool = False
    testPeriod: str = "P5Y0M0D"


@dataclass
class SimulationResult:
    """Result from a simulation with comprehensive data"""
    template: str
    region: str
    settings: SimulationSettings
    # Core metrics
    sharpe: float = 0.0
    fitness: float = 0.0
    turnover: float = 0.0
    returns: float = 0.0
    drawdown: float = 0.0
    margin: float = 0.0
    longCount: int = 0
    shortCount: int = 0
    # Additional metrics (from API)
    pnl: float = 0.0  # PnL data
    volatility: float = 0.0
    max_drawdown: float = 0.0
    win_rate: float = 0.0
    avg_return: float = 0.0
    # Correlation data (stored as JSON string)
    correlations: str = ""  # JSON string of correlation data
    power_pool_corr: str = ""  # Power pool correlations
    prod_corr: str = ""  # Production correlations
    # Checks and validation
    checks: str = ""  # JSON string of checks
    # Status
    success: bool = False
    error_message: str = ""
    alpha_id: str = ""
    timestamp: float = 0.0
    # Raw data for future analysis
    raw_data: str = ""  # JSON string of full API response
    # Optional exact daily history. Empty means the upstream API did not expose it.
    pnl_series: Dict[str, float] = field(default_factory=dict)
    # Deterministic bridge identity assigned by ResearchPipeline.
    trial_id: str = ""
    # True only when polling reached a remote terminal state.
    remote_terminal: bool = False
    # The platform's own last word, verbatim: one of the documented eight
    # (`2.md:4830`). Empty when polling never saw a status at all. This exists so
    # `WARNING` is distinguishable from `COMPLETE` downstream (B7.md §12 row 2) --
    # both are terminal successes carrying an alpha, but a `WARNING` alpha has a
    # platform-side caveat on it and `success=True` alone cannot say so.
    platform_status: str = ""


class SimulatorTester:
    """
    Handles simulation submission and monitoring
    
    Separated from template generation for modularity.
    """
    
    def __init__(
        self,
        session: requests.Session,
        region_configs: Dict,
        template_generator=None,
        research_pipeline=None,
        research_orchestrator=None,
        rate_limit_store=None,
        quartermaster=None,
        simulation_jobs=None,
    ):
        """
        Initialize simulator tester
        
        Args:
            session: Authenticated requests session
            region_configs: Region configuration dictionary
            template_generator: Optional reference to template generator for re-authentication
            simulation_jobs: Optional B7 ``SimulationJobs``. Present only when the
                deployment has a simulation store; :meth:`submit_multisim` refuses
                without it rather than growing a second batch-POST implementation.
        """
        self.sess = session
        self.region_configs = region_configs
        self.template_generator = template_generator  # For re-authentication if needed
        self.executor = ThreadPoolExecutor(max_workers=8)
        self.active_simulations = {}  # {alpha_id: Future}
        self.research_pipeline = research_pipeline
        self.research_orchestrator = research_orchestrator
        self._trial_ids_by_progress_url: Dict[str, str] = {}
        self._trial_id_lock = threading.Lock()
        self.rate_limit_store = rate_limit_store or GLOBAL_RATE_LIMIT_STORE
        self.quartermaster = quartermaster
        self.simulation_jobs = simulation_jobs
        self._reservation_keys_by_progress_url: Dict[str, str] = {}

    def _capture_response(self, response) -> None:
        """Capture any rate-limit observation and stop biometric retries."""
        self.rate_limit_store.capture(getattr(response, 'headers', {}) or {})
        raise_for_auth_interaction(response)

    def _poll_interval(self, response, *, last_observed: Optional[int]) -> int:
        """The next sleep, honouring `Retry-After` and never speeding up (§21 rule 3).

        B7.md §12 row 2 replaces this module's three hardcoded sleeps. The
        calculation itself is not duplicated here: it is
        `core.simulation.parent_poller.next_interval`, so the legacy monitor and
        B7's poller cannot drift into two different notions of "how long to wait".

        The header is read through `core.worldquant.rate_limit.retry_after_seconds`
        -- the system's single `Retry-After` parser -- rather than off
        ``response.headers`` directly, because both documented forms occur and a
        naive `int()` on an HTTP-date silently yields the fallback.
        """
        headers = getattr(response, 'headers', None) or {}
        try:
            observed = retry_after_seconds(headers)
        except Exception:  # a header shape the parser refuses is not a monitor failure
            observed = None
        return next_interval(
            observed=observed,
            last_observed=last_observed,
            fallback=POLL_INTERVAL_FALLBACK_SECONDS,
        )

    def _settings_payload(self, region: str, settings: SimulationSettings) -> Optional[Dict[str, Any]]:
        """The `settings` object for one POST, region-normalised. `None` on an unknown region.

        Extracted from :meth:`submit_simulation` unchanged so the multisim path
        cannot normalise neutralization differently from the single path. The
        neutralization ladder below is load-bearing policy, not defensive
        clutter: every alpha in this system is risk-neutralized, so `NONE` is
        rewritten rather than honoured.
        """
        from dataclasses import asdict

        region_config = self.region_configs.get(region)
        if not region_config:
            logger.error(f"Unknown region: {region}")
            return None

        settings_dict = asdict(settings)
        settings_dict['region'] = region
        settings_dict['universe'] = region_config.universe
        settings_dict['instrumentType'] = settings.instrumentType

        # Ensure neutralization is always risk neutralized (never "NONE")
        # Use region-specific default if neutralization is NONE or empty
        if settings_dict.get('neutralization') == 'NONE' or not settings_dict.get('neutralization'):
            try:
                from .region_config import get_default_neutralization
                settings_dict['neutralization'] = get_default_neutralization(region)
                logger.info(f"⚠️ Neutralization was NONE or empty, using default risk neutralization: {settings_dict['neutralization']}")
            except ImportError:
                # Try to get from region_config if available
                if hasattr(region_config, 'neutralization'):
                    settings_dict['neutralization'] = region_config.neutralization
                else:
                    settings_dict['neutralization'] = 'INDUSTRY'  # Fallback
                logger.warning(f"⚠️ Neutralization was NONE or empty, using fallback: {settings_dict['neutralization']}")

        # Final check: ensure neutralization is never "NONE"
        if settings_dict.get('neutralization') == 'NONE':
            settings_dict['neutralization'] = 'INDUSTRY'
            logger.warning(f"⚠️ Forced neutralization from NONE to INDUSTRY (all alphas must be risk neutralized)")

        return settings_dict
    
    def submit_multisim(
        self,
        templates: List[str],
        region: str,
        settings: SimulationSettings,
        *,
        hypothesis_version_id: Optional[str] = None,
        family_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Submit 2..10 expressions as one multisim parent. B7.md §12 row 1's added path.

        This method builds payloads and delegates; it does not POST. Everything
        after the translation -- the pack, the reservation, the write-ahead
        `INTENT`, the POST, the journal edge, the poll and the child fan-out -- is
        `SimulationJobs.submit_batch`, so there is exactly one multisim submission
        implementation in the system and it is the journalled one.

        That matters more than the convenience of a local `sess.post`. A batch POST
        that crashes between the request and the response has created up to ten
        alphas that cannot be deleted (§20.1), and the only thing that makes that
        survivable is the `INTENT` row B7 writes first. A second, unjournalled
        multisim path here would be a duplicate-alpha generator with ten times the
        blast radius of the single path.

        Returns the per-batch arms `submit_batch` returns -- `parent_id`, `sent`,
        `state`, `reason_code`, `idempotency_key` -- and an empty list when the
        path is unavailable or the region is unknown. It does **not** raise on a
        refusal: a refusal is an ordinary outcome here, and the caller reads
        ``reason_code``.
        """
        if self.simulation_jobs is None:
            logger.warning(
                "multisim path unavailable: no SimulationJobs wired "
                "(single-simulation submission is unaffected)"
            )
            return []
        expressions = [str(item) for item in (templates or []) if str(item).strip()]
        if not expressions:
            logger.warning("multisim submission asked for with no expressions")
            return []
        settings_dict = self._settings_payload(region, settings)
        if settings_dict is None:
            return []
        # B7's thirteen, not this module's fourteen. `unitHandling`, `maxTrade` and
        # `testPeriod` are dropped deliberately: they are not in
        # `PLATFORM_SETTINGS_FIELDS`, so carrying them into a B7 config would make
        # the config hash depend on fields the wire body never contains, and two
        # runs differing only in a dropped field would hash as different work.
        try:
            from .simulation.contracts import CONFIG_FIELDS
        except ImportError:
            from core.simulation.contracts import CONFIG_FIELDS
        configs = []
        for expression in expressions:
            config = {key: settings_dict[key] for key in CONFIG_FIELDS if key in settings_dict}
            config['type'] = 'REGULAR'
            config['expression'] = expression
            configs.append(config)
        family = family_id or getattr(self.research_pipeline, "budget_family_id", None) or "LEGACY"
        # B5 before B3 (B7.md §12 row 7). The statistical budget is consulted for the
        # whole batch here, while a refusal is still free: after the Quartermaster has
        # reserved, a refusal costs a held slot and a quota unit that then need
        # releasing, and §20.1 says releasing is the dangerous direction.
        authorization = self._authorize_batch(
            len(configs), hypothesis_version_id=hypothesis_version_id, family_id=family
        )
        if authorization is not None and not authorization:
            logger.warning(
                "multisim refused by the statistical budget (%s): %s",
                authorization.reason_code, authorization.detail,
            )
            return []
        outcome = self.simulation_jobs.submit_batch(
            {
                "hypothesis_version_id": hypothesis_version_id or "LEGACY",
                "family_id": family,
                "configs": configs,
            }
        )
        arms = list(outcome.get("batches") or ())
        self._settle_batch_authorization(authorization, arms)
        logger.info(
            "multisim submitted %s expression(s) as %s batch(es), %s sent",
            len(expressions), len(arms), outcome.get("sent", 0),
        )
        return arms

    def _authorize_batch(
        self, child_count: int, *, hypothesis_version_id: Optional[str], family_id: str
    ) -> Any:
        """Ask B5 for the batch's trials, or `None` when no pipeline is wired.

        Fail-soft on shape: a pipeline without the seam (an older build, or a test
        double) is treated as "no budget to consult" rather than an error, because
        refusing to submit over a missing optional collaborator would break every
        deployment that runs `SimulatorTester` on its own.
        """
        pipeline = self.research_pipeline
        authorize = getattr(pipeline, "authorize_batch", None)
        if authorize is None:
            return None
        return authorize(
            child_count=child_count,
            hypothesis_version_id=hypothesis_version_id,
            family_id=family_id,
        )

    def _settle_batch_authorization(self, authorization: Any, arms: List[Dict[str, Any]]) -> None:
        """Give the trials back only when the batch definitely did not happen.

        "Definitely" is the whole condition: nothing sent, and nothing in an unknown
        state. An `UNKNOWN` arm may have created up to ten alphas the platform will
        never let us delete, and releasing its trials would leave those simulations
        uncounted in every DSR/PBO figure derived from the family. Holding them
        costs throughput; releasing them corrupts the statistics.
        """
        if authorization is None or not authorization or not getattr(
            self.research_pipeline, "release_batch_authorization", None
        ):
            return
        states = {str(arm.get("state") or "") for arm in arms}
        if any(arm.get("sent") for arm in arms) or "UNKNOWN" in states or "SENT" in states:
            return
        released = self.research_pipeline.release_batch_authorization(
            authorization, reason=f"multisim not submitted: {sorted(states) or ['NO_BATCH']}"
        )
        if released:
            logger.info("returned %s statistical trial(s) for an unsent batch",
                        getattr(authorization, "child_count", 0))

    def submit_simulation(
        self,
        template: str,
        region: str,
        settings: SimulationSettings
    ) -> Optional[str]:
        """
        Submit a template for simulation
        
        Args:
            template: Alpha expression
            region: Region code
            settings: Simulation settings
            
        Returns:
            Progress URL if successful, None otherwise
        """
        try:
            # Region-normalised settings, shared with the multisim path so the two
            # cannot disagree about neutralization. An unknown region is refused here,
            # before any re-authentication attempt, exactly as it was before.
            settings_dict = self._settings_payload(region, settings)
            if settings_dict is None:
                return None

            # Verify session has cookies before making request (for debugging)
            if not self.sess.cookies:
                logger.warning("⚠️ Session has no cookies - authentication may have expired")
                # Try to re-authenticate if template_generator is available
                if self.template_generator:
                    logger.info("Attempting to re-authenticate...")
                    self.template_generator.setup_auth()

            trial_id = None
            if self.research_pipeline is not None:
                screening = self.research_pipeline.screen_candidate(
                    template,
                    region=region,
                    universe=settings_dict.get('universe'),
                    settings=settings,
                )
                if not screening.accepted:
                    logger.info("Critic rejected candidate before submission: %s", template)
                    return None
                trial_id = screening.trial_id

            simulation_data = {
                'type': 'REGULAR',
                'settings': settings_dict,
                'regular': template
            }

            if self.quartermaster is not None:
                from .quartermaster import CacheHit, Refusal

                # The family is the statistical scope B5 budgets and B5's
                # AttemptLedger reads back out of qm_attempt_ledger. Writing a
                # literal "LEGACY" here severed that seam: remote attempts landed
                # in a family no budget had ever authorised, so they were counted
                # by nobody. Use the pipeline's real family when there is one.
                family_id = getattr(self.research_pipeline, "budget_family_id", None) or "LEGACY"
                reserved = self.quartermaster.reserve(
                    [simulation_data],
                    hypothesis_version_id=trial_id or "LEGACY",
                    family_id=family_id,
                )
                if isinstance(reserved, CacheHit):
                    logger.info("Quartermaster cache hit for region %s", region)
                    return f"cache://{reserved.alpha_ids[0]}" if reserved.alpha_ids else None
                if isinstance(reserved, Refusal):
                    logger.warning("Quartermaster refused simulation: %s", reserved.code)
                    if trial_id and self.research_pipeline:
                        self.research_pipeline.record_submission_failure(trial_id, reserved.code)
                    return None
                submitted = self.quartermaster.submit(reserved)
                if submitted.state != "SUBMITTED" or not submitted.progress_url:
                    if trial_id and self.research_pipeline:
                        self.research_pipeline.record_submission_failure(
                            trial_id, submitted.error_code or submitted.state
                        )
                    return None
                progress_url = submitted.progress_url
                self._reservation_keys_by_progress_url[progress_url] = reserved.key
                if trial_id:
                    with self._trial_id_lock:
                        self._trial_ids_by_progress_url[progress_url] = trial_id
                return progress_url
            
            # The pre-B7 direct-POST path, kept for the single simulation only.
            #
            # §12 row 1 asks that submission go only through the Quartermaster, and
            # the multisim path (`submit_multisim`) honours that with no fallback at
            # all. This branch survives because roughly a dozen existing tests and
            # the legacy UI construct `SimulatorTester` with no Quartermaster, and
            # §12's compatibility clause requires them to keep passing. It is logged
            # so an unnegotiated submission is never silent.
            logger.warning(
                "submitting without a Quartermaster reservation: quota and slots are "
                "not negotiated for this simulation"
            )
            # Use make_api_request if available, otherwise use session directly
            if self.template_generator and hasattr(self.template_generator, 'make_api_request'):
                response = self.template_generator.make_api_request(
                    'POST',
                    'https://api.worldquantbrain.com/simulations',
                    json=simulation_data
                )
            else:
                # Fallback to direct session usage (maintains backward compatibility)
                response = self.sess.post(
                    'https://api.worldquantbrain.com/simulations',
                    json=simulation_data
                )
            self._capture_response(response)
            
            if response.status_code == 201:
                progress_url = response.headers.get('Location')
                if not progress_url:
                    logger.error("No Location header in response")
                    if trial_id and self.research_pipeline:
                        self.research_pipeline.record_submission_failure(trial_id, "No Location header in response")
                    return None
                if trial_id:
                    with self._trial_id_lock:
                        self._trial_ids_by_progress_url[progress_url] = trial_id
                logger.info(f"Submitted simulation: {progress_url} for region {region}")
                return progress_url
            elif response.status_code == 401:
                logger.error(f"Authentication expired - session cookies may have been lost")
                logger.error(f"Response: {response.text}")
                if trial_id and self.research_pipeline:
                    self.research_pipeline.record_submission_failure(
                        trial_id, f"HTTP 401: {response.text}"
                    )
                return None
            else:
                logger.error(f"Failed to submit simulation: {response.status_code} - {response.text}")
                if trial_id and self.research_pipeline:
                    self.research_pipeline.record_submission_failure(
                        trial_id, f"HTTP {response.status_code}: {response.text}"
                    )
                return None
                
        except AuthInteractionRequired:
            raise
        except GovernanceError as exc:
            # A governance refusal is not a transient submission error. Logging it
            # at error level and returning None -- which is what the broad handler
            # below used to do -- silently dropped every candidate while looking
            # like ordinary attrition. Governance failures are re-raised so the
            # caller stops instead of mining into an unbudgeted void.
            logger.critical(
                "B5 governance refused this candidate: %s: %s", type(exc).__name__, exc
            )
            if 'trial_id' in locals() and trial_id and self.research_pipeline:
                self.research_pipeline.record_submission_failure(
                    trial_id, f"{type(exc).__name__}: {exc}"
                )
            raise
        except Exception as e:
            logger.error(f"Error submitting simulation: {e}")
            if 'trial_id' in locals() and trial_id and self.research_pipeline:
                self.research_pipeline.record_submission_failure(trial_id, str(e))
            return None
    
    def monitor_simulation(
        self,
        progress_url: str,
        template: str,
        region: str,
        settings: SimulationSettings,
        max_wait_time: int = 300,
        progress_callback: Optional[Callable[[float, str, str], None]] = None,
    ) -> SimulationResult:
        result = self._monitor_simulation_unfinalized(
            progress_url, template, region, settings, max_wait_time, progress_callback
        )
        reservation_key = self._reservation_keys_by_progress_url.get(progress_url)
        if reservation_key and self.quartermaster is not None:
            simulation_id = progress_url.rsplit("/", 1)[-1] if "/" in progress_url else progress_url
            if result.remote_terminal:
                alpha_ids = (result.alpha_id,) if result.alpha_id else ()
                simulation_ids = (simulation_id,) if simulation_id else ()
                self.quartermaster.record_simulation_result(
                    reservation_key,
                    alpha_ids=alpha_ids,
                    simulation_ids=simulation_ids,
                )
            else:
                detail = (result.error_message or "monitoring did not reach terminal state")[:200]
                self.quartermaster.mark_monitoring_unknown(
                    reservation_key,
                    error_detail=detail,
                )
        if self.research_pipeline is not None:
            with self._trial_id_lock:
                trial_id = self._trial_ids_by_progress_url.get(progress_url)
            if trial_id:
                self.research_pipeline.finalize_simulation(trial_id, result)
                result.trial_id = trial_id
                # Remove the binding only after canonical persistence succeeds;
                # a storage failure must remain retryable without losing identity.
                with self._trial_id_lock:
                    self._trial_ids_by_progress_url.pop(progress_url, None)
                if self.research_orchestrator is not None:
                    try:
                        self.research_orchestrator.analyze_trial(trial_id)
                    except Exception:
                        # The simulation and canonical Trial Record are already
                        # durable. Post-trial failures remain retryable through
                        # the workbench and must not turn a real simulation into
                        # a failed/lost result.
                        logger.exception(
                            "Post-trial orchestration failed for trial %s", trial_id
                        )
        return result

    def _monitor_simulation_unfinalized(
        self, 
        progress_url: str, 
        template: str, 
        region: str, 
        settings: SimulationSettings,
        max_wait_time: int = 300,
        progress_callback: Optional[Callable[[float, str, str], None]] = None
    ) -> SimulationResult:
        """
        Monitor a simulation until completion
        
        Args:
            progress_url: Progress URL from submission
            template: Original template
            region: Region code
            settings: Simulation settings
            max_wait_time: Maximum wait time in seconds
            progress_callback: Optional callback(progress_percent, message, api_status) for progress updates
            
        Returns:
            SimulationResult
        """
        start_time = time.time()
        alpha_id = ""
        last_status = ""
        last_progress_update = 0
        # The monotone poll interval. `None` until the first response, after which
        # it only ever rises (§21 rule 3): a platform that once asked for sixty
        # seconds has not withdrawn the request by omitting the header next time.
        last_interval: Optional[int] = None
        # The platform's own last word, kept so a `WARNING` result is
        # distinguishable from a `COMPLETE` one after the fact.
        platform_status = ""
        
        while time.time() - start_time < max_wait_time:
            try:
                # Use make_api_request if available for better session persistence
                if self.template_generator and hasattr(self.template_generator, 'make_api_request'):
                    response = self.template_generator.make_api_request(
                        'GET',
                        progress_url
                    )
                else:
                    response = self.sess.get(progress_url)
                self._capture_response(response)
                
                if response.status_code == 401:
                    logger.warning("Session expired, need to re-authenticate")
                    # Try to re-authenticate if template_generator is available
                    if self.template_generator:
                        logger.info("Attempting to re-authenticate...")
                        self.template_generator.setup_auth()
                        # Retry the request
                        if hasattr(self.template_generator, 'make_api_request'):
                            response = self.template_generator.make_api_request(
                                'GET',
                                progress_url
                            )
                        else:
                            response = self.sess.get(progress_url)
                        self._capture_response(response)
                    
                    if response.status_code == 401:
                        return SimulationResult(
                            template=template,
                            region=region,
                            settings=settings,
                            success=False,
                            error_message="Authentication expired",
                            alpha_id=alpha_id,
                            timestamp=time.time(),
                            remote_terminal=False,
                            platform_status=platform_status,
                        )
                
                if response.status_code != 200:
                    # Calculate progress based on elapsed time (rough estimate)
                    elapsed = time.time() - start_time
                    estimated_progress = min(90.0, (elapsed / max_wait_time) * 100)
                    if progress_callback:
                        progress_callback(estimated_progress, f"Waiting for response... (HTTP {response.status_code})", "WAITING")
                    last_interval = self._poll_interval(response, last_observed=last_interval)
                    time.sleep(last_interval)
                    continue
                
                data = response.json()
                status = data.get('status', 'UNKNOWN')
                
                # Calculate elapsed time once
                elapsed = time.time() - start_time
                
                # Handle empty or missing status - treat as PENDING if just submitted
                if status == 'UNKNOWN' or not status:
                    # If we just started monitoring (elapsed < 10s), treat as PENDING
                    if elapsed < 10:
                        status = 'PENDING'
                        logger.debug(f"Status missing/unknown in API response, treating as PENDING (elapsed: {elapsed:.1f}s)")
                    else:
                        # Log the actual response for debugging
                        logger.warning(f"Unknown status in API response: {data}")
                
                # Calculate progress based on status and elapsed time
                #
                # `reading` replaces the string comparisons that used to run here.
                # The chain below had three terminal words in it -- `COMPLETE`,
                # `FAILED`, `ERROR` -- and the platform documents eight
                # (`2.md:4830`). `WARNING`, `CANCELLED`, `TIMEOUT` and `FAIL` all
                # fell through to the "unknown status, estimate based on time"
                # branch, so a finished simulation kept being polled until
                # `max_wait_time` expired and then returned a timeout. For
                # `WARNING` that also discarded an alpha the platform had already
                # created.
                reading = read_status(status)
                if status_map.is_known(reading.name):
                    # Only the platform's own eight are recorded. A legacy synonym is
                    # this module's word, not the platform's, and putting it in a
                    # field documented as "the platform's last word" would make the
                    # field unusable for the one thing it exists for.
                    platform_status = reading.name
                if not reading.known:
                    logger.warning("Unrecognised simulation status %r; still waiting", status)
                if reading.terminal and reading.success:
                    progress_percent = 100.0
                    progress_msg = (
                        "⚠️ Simulation complete with warnings"
                        if reading.warning
                        else "✅ Simulation complete"
                    )
                elif reading.terminal:
                    progress_percent = 100.0
                    progress_msg = f"❌ Simulation {reading.name.lower()}: {str(data.get('message', 'Unknown error'))[:50]}"
                elif reading.name in _LEGACY_PENDING_STATUSES or reading.name == 'WAITING':
                    # Treat various "just submitted" statuses as PENDING
                    progress_percent = min(15.0, (elapsed / max_wait_time) * 15)
                    progress_msg = f"⏳ Simulation pending... ({int(elapsed)}s)"
                elif reading.name in _LEGACY_RUNNING_STATUSES or reading.name == 'SIMULATING':
                    # Estimate progress: assume simulations take 30-120 seconds typically
                    # Use elapsed time as rough estimate, but show more granular progress
                    base_progress = 15.0  # Start at 15% after submission
                    time_based_progress = min(85.0, (elapsed / max_wait_time) * 70)  # Use 70% of range for time-based
                    progress_percent = min(95.0, base_progress + time_based_progress)
                    progress_msg = f"🔄 Simulation running... ({int(elapsed)}s elapsed)"
                else:
                    # A status neither vocabulary contains. Estimated from elapsed
                    # time and treated as pre-terminal, which is §1.4's
                    # conservative branch: guessing "terminal" on a word we do not
                    # know would discard a simulation that may still be running.
                    if elapsed < 30:
                        # Early stage - treat as PENDING
                        progress_percent = min(15.0, (elapsed / max_wait_time) * 15)
                        progress_msg = f"⏳ Simulation initializing... ({int(elapsed)}s)"
                        logger.debug(f"Unknown status '{status}' treated as PENDING (early stage)")
                    else:
                        # Later stage - treat as RUNNING
                        base_progress = 15.0
                        time_based_progress = min(85.0, (elapsed / max_wait_time) * 70)
                        progress_percent = min(95.0, base_progress + time_based_progress)
                        progress_msg = f"🔄 Simulation in progress... ({int(elapsed)}s)"
                        logger.debug(f"Unknown status '{status}' treated as RUNNING (later stage)")
                
                # Call progress callback if provided (throttle to every 2 seconds to avoid spam)
                current_time = time.time()
                if progress_callback and (current_time - last_progress_update >= 2.0 or status != last_status):
                    progress_callback(progress_percent, progress_msg, status)
                    last_progress_update = current_time
                
                # Update last_status for next iteration
                last_status = status
                
                if reading.terminal and reading.carries_alpha:
                    # `COMPLETE` and `WARNING` both land here (`2.md:4833`): both are
                    # terminal successes carrying an `alpha` id, and the difference
                    # between them survives in `platform_status` on the result.
                    # Get alpha ID from the simulation response
                    alpha_id_raw = data.get('alpha', '')
                    # Ensure alpha_id is a string, not a tuple or list
                    if isinstance(alpha_id_raw, (tuple, list)):
                        alpha_id = str(alpha_id_raw[0]) if alpha_id_raw else ''
                    else:
                        alpha_id = str(alpha_id_raw) if alpha_id_raw else ''
                    if not alpha_id:
                        logger.error("No alpha ID in completed simulation response")
                        return SimulationResult(
                            template=template,
                            region=region,
                            settings=settings,
                            success=False,
                            error_message="No alpha ID in response",
                            alpha_id="",
                            timestamp=time.time(),
                            remote_terminal=True,
                            platform_status=platform_status,
                        )
                    
                    # Learn from simulation error if template_generator has validator
                    if self.template_generator and hasattr(self.template_generator, 'template_validator'):
                        validator = self.template_generator.template_validator
                        if validator:
                            validator.learn_from_simulation_error(template, "No alpha ID in response")
                    
                    # Get alpha details from the alpha endpoint
                    if self.template_generator and hasattr(self.template_generator, 'make_api_request'):
                        alpha_response = self.template_generator.make_api_request(
                            'GET',
                            f'https://api.worldquantbrain.com/alphas/{alpha_id}'
                        )
                    else:
                        alpha_response = self.sess.get(f'https://api.worldquantbrain.com/alphas/{alpha_id}')
                    self._capture_response(alpha_response)
                    
                    if alpha_response.status_code == 200:
                        import json
                        alpha_data = alpha_response.json()
                        is_data = alpha_data.get('is', {})
                        
                        # Extract all available data
                        correlations_data = alpha_data.get('correlations', {})
                        power_pool_corr = correlations_data.get('powerPool', {})
                        prod_corr = correlations_data.get('prod', {})
                        checks_data = is_data.get('checks', [])
                        
                        # Calculate additional metrics
                        pnl = is_data.get('pnl', is_data.get('returns', 0.0))  # PnL or returns
                        volatility = is_data.get('volatility', 0.0)
                        max_drawdown = is_data.get('maxDrawdown', is_data.get('drawdown', 0.0))
                        
                        # Store raw data as JSON for future analysis
                        raw_data_json = json.dumps(alpha_data)
                        pnl_series = self._extract_pnl_series(alpha_data)
                        correlations_json = json.dumps(correlations_data) if correlations_data else ""
                        power_pool_json = json.dumps(power_pool_corr) if power_pool_corr else ""
                        prod_corr_json = json.dumps(prod_corr) if prod_corr else ""
                        checks_json = json.dumps(checks_data) if checks_data else ""
                        
                        # Check for warnings (v2 style: mark warnings as red if no red errors)
                        has_warnings = self._has_warnings_only(checks_data)
                        # If there are warnings but no red errors, mark as failed (red) like v2
                        is_success = not has_warnings
                        warning_message = ""
                        if has_warnings:
                            warning_message = "Alpha has warnings (marked as red per v2 behavior)"
                        elif reading.warning:
                            # A platform-level `WARNING` with clean checks. The alpha is
                            # real, so `success` stands; the caveat is recorded rather
                            # than dropped, because `platform_status` alone is easy for
                            # a downstream reader to miss.
                            warning_message = "Platform reported WARNING for this simulation"

                        return SimulationResult(
                            template=template,
                            region=region,
                            settings=settings,
                            sharpe=is_data.get('sharpe', 0.0),
                            fitness=is_data.get('fitness', 0.0),
                            turnover=is_data.get('turnover', 0.0),
                            returns=is_data.get('returns', 0.0),
                            drawdown=is_data.get('drawdown', 0.0),
                            margin=is_data.get('margin', 0.0),
                            longCount=is_data.get('longCount', 0),
                            shortCount=is_data.get('shortCount', 0),
                            pnl=pnl,
                            volatility=volatility,
                            max_drawdown=max_drawdown,
                            win_rate=is_data.get('winRate', 0.0),
                            avg_return=is_data.get('avgReturn', 0.0),
                            correlations=correlations_json,
                            power_pool_corr=power_pool_json,
                            prod_corr=prod_corr_json,
                            checks=checks_json,
                            success=is_success,
                            error_message=warning_message,
                            alpha_id=alpha_id,
                            timestamp=time.time(),
                            raw_data=raw_data_json,
                            pnl_series=pnl_series,
                            remote_terminal=True,
                            platform_status=platform_status,
                        )
                    else:
                        error_msg = f"Failed to get alpha details: {alpha_response.status_code}"
                        
                        # Learn from error
                        if self.template_generator and hasattr(self.template_generator, 'template_validator'):
                            validator = self.template_generator.template_validator
                            if validator:
                                validator.learn_from_simulation_error(template, error_msg)
                        
                        return SimulationResult(
                            template=template,
                            region=region,
                            settings=settings,
                            success=False,
                            error_message=error_msg,
                            alpha_id=alpha_id,
                            timestamp=time.time(),
                            remote_terminal=True,
                            platform_status=platform_status,
                        )
                elif reading.terminal:
                    # `ERROR`, `FAIL`, `TIMEOUT`, `CANCELLED` and this module's
                    # legacy `FAILED`. All five are over and none carries an alpha,
                    # so there is nothing to fetch and nothing to wait for.
                    error_msg = data.get('message', 'Unknown error') or reading.name
                    
                    # Learn from simulation error
                    if self.template_generator and hasattr(self.template_generator, 'template_validator'):
                        validator = self.template_generator.template_validator
                        if validator:
                            validator.learn_from_simulation_error(template, error_msg)
                    
                    return SimulationResult(
                        template=template,
                        region=region,
                        settings=settings,
                        success=False,
                        error_message=error_msg,
                        alpha_id=alpha_id,
                        timestamp=time.time(),
                        remote_terminal=True,
                        platform_status=platform_status,
                    )
                
                # Wait before checking again, at whatever interval the platform last
                # asked for (`Retry-After`) or B1's fallback -- never faster than the
                # previous wait. The 5s constant that used to be here ignored the
                # header entirely, which is the one compliance rule §21 states
                # without qualification.
                last_interval = self._poll_interval(response, last_observed=last_interval)
                time.sleep(last_interval)

            except AuthInteractionRequired:
                raise
            except Exception as e:
                logger.error(f"Error monitoring simulation {progress_url}: {e}")
                # No response to read a header off, so the last honoured interval
                # stands and B1's fallback is the floor.
                last_interval = next_interval(
                    observed=None,
                    last_observed=last_interval,
                    fallback=POLL_INTERVAL_FALLBACK_SECONDS,
                )
                time.sleep(last_interval)
        
        # Timeout
        return SimulationResult(
            template=template,
            region=region,
            settings=settings,
            success=False,
            error_message="Simulation timeout",
            alpha_id=alpha_id,
            timestamp=time.time(),
            remote_terminal=False,
            platform_status=platform_status,
        )
    
    @staticmethod
    def _extract_pnl_series(alpha_data: Mapping[str, Any]) -> Dict[str, float]:
        """Extract only an explicitly supplied daily PnL structure.

        Scalar summary PnL/returns is intentionally never expanded into a
        synthetic series.
        """
        candidates = [alpha_data.get(key) for key in ("pnl_series", "pnlSeries", "daily_pnl", "dailyPnl")]
        is_data = alpha_data.get("is")
        if isinstance(is_data, Mapping):
            candidates.extend(is_data.get(key) for key in ("pnl_series", "pnlSeries", "daily_pnl", "dailyPnl"))
        raw = next((value for value in candidates if value is not None), None)
        if isinstance(raw, Mapping):
            output = {}
            for date, value in raw.items():
                try:
                    output[str(date)] = float(value)
                except (TypeError, ValueError):
                    return {}
            return output
        if isinstance(raw, list):
            output = {}
            for item in raw:
                if isinstance(item, Mapping):
                    date = item.get("date", item.get("trade_date", item.get("tradeDate")))
                    value = item.get("pnl", item.get("value", item.get("returns")))
                    if date is None or value is None:
                        return {}
                    try:
                        output[str(date)] = float(value)
                    except (TypeError, ValueError):
                        return {}
                elif isinstance(item, (tuple, list)) and len(item) == 2:
                    try:
                        output[str(item[0])] = float(item[1])
                    except (TypeError, ValueError):
                        return {}
                else:
                    return {}
            return output
        return {}

    def _has_warnings_only(self, checks_data: List) -> bool:
        """
        Check if alpha has warnings but no red errors (v2 behavior: mark as red)
        
        Args:
            checks_data: List of check objects from API
            
        Returns:
            True if there are warnings but no red errors
        """
        if not checks_data:
            return False
        
        has_red_error = False
        has_warning = False
        
        for check in checks_data:
            if isinstance(check, dict):
                # Check for red errors (status: 'ERROR' or 'FAILED' or similar)
                status = check.get('status', '').upper()
                check_type = check.get('type', '').upper()
                severity = check.get('severity', '').upper()
                
                # Red errors typically have status ERROR, FAILED, or severity ERROR
                if status in ['ERROR', 'FAILED', 'RED'] or severity == 'ERROR':
                    has_red_error = True
                    break
                
                # Warnings typically have status WARNING, severity WARNING, or type WARNING
                if status == 'WARNING' or severity == 'WARNING' or check_type == 'WARNING':
                    has_warning = True
            elif isinstance(check, str):
                # Handle string format checks
                check_upper = check.upper()
                if 'ERROR' in check_upper or 'FAILED' in check_upper or 'RED' in check_upper:
                    has_red_error = True
                    break
                if 'WARNING' in check_upper:
                    has_warning = True
        
        # Return True if there are warnings but no red errors (v2 behavior)
        return has_warning and not has_red_error
    
    def simulate_template_concurrent(
        self, 
        template: str, 
        region: str, 
        settings: SimulationSettings
    ) -> Future:
        """
        Submit and monitor simulation concurrently
        
        Args:
            template: Alpha expression
            region: Region code
            settings: Simulation settings
            
        Returns:
            Future object for the simulation
        """
        def run_simulation():
            progress_url = self.submit_simulation(template, region, settings)
            if not progress_url:
                return SimulationResult(
                    template=template,
                    region=region,
                    settings=settings,
                    success=False,
                    error_message="Failed to submit",
                    timestamp=time.time()
                )
            
            return self.monitor_simulation(progress_url, template, region, settings)
        
        future = self.executor.submit(run_simulation)
        return future
    
    def simulate_batch(
        self, 
        templates: List[str], 
        region: str, 
        settings: SimulationSettings
    ) -> List[Future]:
        """
        Submit multiple simulations concurrently
        
        Args:
            templates: List of alpha expressions
            region: Region code
            settings: Simulation settings
            
        Returns:
            List of Future objects
        """
        futures = []
        for template in templates:
            future = self.simulate_template_concurrent(template, region, settings)
            futures.append(future)
            time.sleep(0.5)  # Rate limiting
        
        logger.info(f"Submitted {len(futures)} simulations for region {region}")
        return futures
    
    def wait_for_results(self, futures: List[Future], timeout: int = 600) -> List[SimulationResult]:
        """
        Wait for simulation results
        
        Args:
            futures: List of Future objects
            timeout: Maximum wait time
            
        Returns:
            List of SimulationResult objects
        """
        results = []
        start_time = time.time()
        
        for future in futures:
            if time.time() - start_time > timeout:
                logger.warning("Timeout waiting for results")
                break
            
            try:
                result = future.result(timeout=timeout)
                results.append(result)
            except Exception as e:
                logger.error(f"Error getting result: {e}")
                results.append(SimulationResult(
                    template="",
                    region="",
                    settings=SimulationSettings(),
                    success=False,
                    error_message=str(e),
                    timestamp=time.time()
                ))
        
        return results
