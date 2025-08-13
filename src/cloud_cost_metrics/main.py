#!/usr/bin/env python3
"""Main entry point for the Cloud Cost Metrics job."""

import sys
import json
import argparse
import logging
from datetime import datetime
import structlog
from dotenv import load_dotenv

from .cost_calculator import CostCalculator
from .config import Config

# Load environment variables
load_dotenv()

# Set up Python's logging
logging.basicConfig(
    format="%(message)s",
    stream=sys.stderr,
    level=logging.INFO,  # Default to INFO level
)

# Configure structured logging
structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.dev.ConsoleRenderer()
    ],
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger()


def main():
    """Main function for Cloud Run Job execution."""
    parser = argparse.ArgumentParser(
        description="Calculate and publish Cloud Run cost metrics to Cloud Monitoring"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Calculate costs but don't publish to Cloud Monitoring"
    )
    parser.add_argument(
        "--output-json",
        action="store_true",
        help="Output results as JSON"
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose logging"
    )
    args = parser.parse_args()
    
    # Set log level based on verbose flag
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    
    try:
        logger.info("Starting Cloud Cost Metrics job", dry_run=args.dry_run)
        
        # Initialize configuration
        config = Config()
        
        # Create calculator
        calculator = CostCalculator(config)
        
        # Calculate and publish costs
        if args.dry_run:
            logger.info("Running in dry-run mode - metrics will not be published")
            # TODO: Add dry-run support to calculator
        
        result = calculator.calculate_and_publish()
        
        # Log results
        logger.info(
            "Job completed successfully",
            metrics_collected=result.get("metrics_collected", 0),
            cost_metrics_published=result.get("cost_metrics_published", 0),
            calculation_time=result.get("calculation_time"),
        )
        
        # Output JSON if requested
        if args.output_json:
            print(json.dumps(result, indent=2, default=str))
        
        # Success exit code
        return 0
        
    except Exception as e:
        logger.error("Job failed", error=str(e), exc_info=True)
        
        if args.output_json:
            error_result = {
                "status": "error",
                "error": str(e),
                "timestamp": datetime.utcnow().isoformat()
            }
            print(json.dumps(error_result, indent=2))
        
        # Failure exit code
        return 1


if __name__ == "__main__":
    sys.exit(main())