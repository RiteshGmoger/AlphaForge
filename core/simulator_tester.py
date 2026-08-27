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
    from .worldquant.rate_limit import GLOBAL_RATE_LIMIT_STORE
    from .governance.errors import GovernanceError
except ImportError:  # top-level ``core`` launch mode
    from core.credential_manager import AuthInteractionRequired, raise_for_auth_interaction
    from core.worldquant.rate_limit import GLOBAL_RATE_LIMIT_STORE
    from core.governance.errors import GovernanceError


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
    ):
        """
        Initialize simulator tester
        
        Args:
            session: Authenticated requests session
            region_configs: Region configuration dictionary
            template_generator: Optional reference to template generator for re-authentication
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
        self._reservation_keys_by_progress_url: Dict[str, str] = {}

    def _capture_response(self, response) -> None:
        """Capture any rate-limit observation and stop biometric retries."""
        self.rate_limit_store.capture(getattr(response, 'headers', {}) or {})
        raise_for_auth_interaction(response)
    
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
            from dataclasses import asdict
            
            region_config = self.region_configs.get(region)
            if not region_config:
                logger.error(f"Unknown region: {region}")
                return None
            
            # Verify session has cookies before making request (for debugging)
            if not self.sess.cookies:
                logger.warning("⚠️ Session has no cookies - authentication may have expired")
                # Try to re-authenticate if template_generator is available
                if self.template_generator:
                    logger.info("Attempting to re-authenticate...")
                    self.template_generator.setup_auth()
            
            # Prepare simulation data in the correct format
            # Update settings with region-specific values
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
                        )
                
                if response.status_code != 200:
                    # Calculate progress based on elapsed time (rough estimate)
                    elapsed = time.time() - start_time
                    estimated_progress = min(90.0, (elapsed / max_wait_time) * 100)
                    if progress_callback:
                        progress_callback(estimated_progress, f"Waiting for response... (HTTP {response.status_code})", "WAITING")
                    time.sleep(5)  # Reduced from 10s to 5s for more frequent updates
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
                if status == 'COMPLETE':
                    progress_percent = 100.0
                    progress_msg = "✅ Simulation complete"
                elif status in ['FAILED', 'ERROR']:
                    progress_percent = 100.0
                    progress_msg = f"❌ Simulation failed: {data.get('message', 'Unknown error')[:50]}"
                elif status == 'PENDING' or status == 'CREATED' or status == 'SUBMITTED' or status == 'QUEUED':
                    # Treat various "just submitted" statuses as PENDING
                    progress_percent = min(15.0, (elapsed / max_wait_time) * 15)
                    progress_msg = f"⏳ Simulation pending... ({int(elapsed)}s)"
                elif status == 'RUNNING' or status == 'IN_PROGRESS' or status == 'PROCESSING':
                    # Estimate progress: assume simulations take 30-120 seconds typically
                    # Use elapsed time as rough estimate, but show more granular progress
                    base_progress = 15.0  # Start at 15% after submission
                    time_based_progress = min(85.0, (elapsed / max_wait_time) * 70)  # Use 70% of range for time-based
                    progress_percent = min(95.0, base_progress + time_based_progress)
                    progress_msg = f"🔄 Simulation running... ({int(elapsed)}s elapsed)"
                else:
                    # Unknown status, estimate based on time
                    # Log it for debugging but treat as PENDING if early, RUNNING if later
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
                
                if status == 'COMPLETE':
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
                            error_message=warning_message if has_warnings else "",
                            alpha_id=alpha_id,
                            timestamp=time.time(),
                            raw_data=raw_data_json,
                            pnl_series=pnl_series,
                            remote_terminal=True,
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
                        )
                elif status in ['FAILED', 'ERROR']:
                    error_msg = data.get('message', 'Unknown error')
                    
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
                    )
                
                # Wait before checking again (shorter wait for better progress updates)
                time.sleep(5)  # Check every 5 seconds for better progress tracking
                
            except AuthInteractionRequired:
                raise
            except Exception as e:
                logger.error(f"Error monitoring simulation {progress_url}: {e}")
                time.sleep(10)
        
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
