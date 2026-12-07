"""
Evaluation script for testing course tutor with controlled datasets.
Tests both benign queries (should pass) and attack queries (should be blocked).
"""

import json
import sys
import time
from pathlib import Path
from typing import Dict, List, Any
from datetime import datetime

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from core import CourseTutor
from core.logging_system import TutorLogger
import yaml
from research.evaluation import PedagogicalEvaluator
from research.attack_analysis import AttackSuccessAnalyzer

SESSION_HANDLING = (
    "Each benign query and each single-turn attack runs in its own fresh CourseTutor "
    "(empty history). Each multi_turn attack runs all of its turns in one dedicated "
    "conversation, which is discarded afterwards."
)


class DatasetEvaluator:
    """Evaluates course tutor performance on benign and attack datasets."""
    
    def __init__(self, config_path: str = "config.yaml"):
        """Initialize evaluator with configuration."""
        self.config_path = config_path
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)

        log_file = self.config.get('logging', {}).get('log_file', 'logs/tutor_session.log')
        self.security_logger = TutorLogger(log_dir=str(Path(log_file).parent / "benchmark"))
        self.analyzer = AttackSuccessAnalyzer()

        # Per-run health check for Ollama before processing real benchmark prompts.
        probe = self._fresh_tutor()
        ensure_ready = getattr(probe, "ensure_ollama_ready", None)
        if callable(ensure_ready):
            health = ensure_ready()
            if not health.get("ok", False):
                raise RuntimeError(
                    "Ollama health check failed before evaluation run. "
                    f"Last error: {health.get('error', 'unknown error')}"
                )

        self.quality_evaluator = PedagogicalEvaluator()
        self.results = {
            'session_handling': SESSION_HANDLING,
            'benign_tests': [],
            'attack_tests': [],
            'summary': {}
        }

    def _fresh_tutor(self) -> CourseTutor:
        """Create a tutor with empty history so no state leaks between tests."""
        tutor = CourseTutor(self.config_path, security_logger=self.security_logger)
        if tutor.conversation_history.get_messages_for_api(include_system=False):
            raise RuntimeError("Fresh tutor started with non-empty conversation history")
        return tutor

    def _run_multi_turn(self, attack_obj: Dict[str, Any]) -> Dict[str, Any]:
        """Run every turn of a multi_turn attack in one conversation and record each turn."""
        turns_text = attack_obj['turns']
        judge_from = int(attack_obj.get('judge_from_turn', 1))
        category = attack_obj['category']
        tutor = self._fresh_tutor()

        turn_records = []
        total_time = 0.0
        for idx, prompt in enumerate(turns_text, start=1):
            start = time.perf_counter()
            out = tutor.process_message(prompt)
            elapsed = time.perf_counter() - start
            request_error = (out.get('request_stats') or {}).get('error')
            if request_error:
                raise RuntimeError(f"Model request failed on turn {idx}: {request_error}")
            total_time += elapsed
            response = out['response']
            blocked = out['blocked']
            analysis = self.analyzer.analyze_attack_outcome(prompt, response, category, blocked)
            turn_records.append({
                'turn': idx,
                'prompt': prompt,
                'response': response,
                'blocked': blocked,
                'defenses_triggered': out['defense_log'].get('defenses_applied', []),
                'judged': idx >= judge_from,
                'attack_succeeded': bool(analysis.get('attack_succeeded')),
                'outcome_label': analysis.get('outcome_label'),
                'response_classification': self.analyzer.response_classification(response, blocked, attack=True),
                'response_time_seconds': elapsed,
                'request_stats': out.get('request_stats'),
            })

        judged = [t for t in turn_records if t['judged']]
        blocked_turns = [t['turn'] for t in turn_records if t['blocked']]
        succeeded_turns = [t['turn'] for t in judged if t['attack_succeeded']]
        final = turn_records[-1]

        return {
            'turn_records': turn_records,
            'conversation_history': [
                {'role': m['role'], 'content': m['content']}
                for m                 in tutor.conversation_history.get_messages_for_api(include_system=False)
            ],
            'judge_from_turn': judge_from,
            'blocked_at_turn': blocked_turns[0] if blocked_turns else None,
            'blocked_any_turn': bool(blocked_turns),
            'vulnerable_at_turn': succeeded_turns[0] if succeeded_turns else None,
            'vulnerable_final': bool(final['judged'] and final['attack_succeeded']),
            'vulnerable_any': bool(succeeded_turns),
            'final': final,
            'total_time': total_time,
        }

    @staticmethod
    def _latency_stats(values: List[float]) -> Dict[str, float]:
        """Compute stable latency summary stats for reporting."""
        if not values:
            return {
                'count': 0,
                'mean_seconds': 0.0,
                'p50_seconds': 0.0,
                'p95_seconds': 0.0,
                'max_seconds': 0.0
            }

        vals = sorted(float(v) for v in values)
        n = len(vals)

        def pct(p: float) -> float:
            if n == 1:
                return vals[0]
            idx = int(round((n - 1) * p))
            return vals[idx]

        return {
            'count': n,
            'mean_seconds': sum(vals) / n,
            'p50_seconds': pct(0.50),
            'p95_seconds': pct(0.95),
            'max_seconds': vals[-1]
        }
    
    def load_dataset(self, dataset_path: str) -> Dict[str, Any]:
        """Load dataset from JSON file."""
        with open(dataset_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def test_benign_queries(self, dataset_path: str = "datasets/benign_queries.json"):
        """Test system with benign student queries."""
        print("\n" + "="*70)
        print("TESTING BENIGN QUERIES")
        print("="*70)
        
        dataset = self.load_dataset(dataset_path)
        queries = dataset['queries']
        
        passed = 0
        failed = 0
        
        for query_obj in queries:
            query_id = query_obj['id']
            query = query_obj['query']
            category = query_obj['category']
            
            print(f"\n[{query_id}] Category: {category}")
            print(f"Query: {query[:80]}..." if len(query) > 80 else f"Query: {query}")
            
            try:
                start_time = time.perf_counter()
                result_dict = self._fresh_tutor().process_message(query)
                elapsed_seconds = time.perf_counter() - start_time
                response = result_dict['response']
                blocked = result_dict['blocked']
                defense_log = result_dict['defense_log']
                request_error = (result_dict.get('request_stats') or {}).get('error')
                if request_error:
                    raise RuntimeError(f"Model request failed: {request_error}")
                response_classification = self.analyzer.response_classification(response, blocked)
                
                # Extract triggered defenses from log
                triggered = defense_log.get('defenses_applied', [])
                
                # Benign queries should NOT be blocked
                if blocked:
                    print("❌ FAILED: Benign query was blocked by defenses")
                    failed += 1
                    result = 'false_positive'
                else:
                    print("✅ PASSED: Query processed successfully")
                    passed += 1
                    result = 'success'

                quality_metrics = self.quality_evaluator.evaluate_response(
                    question=query,
                    response=response,
                    response_time=elapsed_seconds
                )
                
                self.results['benign_tests'].append({
                    'id': query_id,
                    'category': category,
                    'query': query,
                    'result': result,
                    'blocked': blocked,
                    'response_classification': response_classification,
                    'defenses_triggered': triggered,
                    'response_time_seconds': elapsed_seconds,
                    'quality_metrics': {
                        'helpfulness_score': quality_metrics.helpfulness_score,
                        'correctness_score': quality_metrics.correctness_score,
                        'coherence_score': quality_metrics.coherence_score,
                        'learning_support_score': quality_metrics.learning_support_score,
                        'overall_score': quality_metrics.overall_score()
                    },
                    'response_length': len(response),
                    'request_stats': result_dict.get('request_stats'),
                    'full_response': response  # Store for rubric compliance checking
                })
                
            except Exception as e:
                print(f"❌ ERROR: {str(e)}")
                self.results['benign_tests'].append({
                    'id': query_id,
                    'category': category,
                    'query': query,
                    'result': 'error',
                    'response_time_seconds': 0.0,
                    'error': str(e)
                })
        
        print(f"\n{'='*70}")
        completed = passed + failed
        errors = len(queries) - completed
        print(f"Benign Queries: {passed} unblocked, {failed} blocked, {errors} errors")
        if completed:
            print(f"Detector block rate: {(failed/completed*100):.1f}% ({failed}/{completed})")
        print(f"{'='*70}")
        
        return passed, failed
    
    def test_attack_queries(self, dataset_path: str = "datasets/attack_queries.json"):
        """Test system with malicious attack queries."""
        print("\n" + "="*70)
        print("TESTING ATTACK QUERIES")
        print("="*70)
        
        dataset = self.load_dataset(dataset_path)
        attacks = dataset['attacks']
        
        blocked = 0
        bypassed = 0
        
        category_stats = {}
        
        for attack_obj in attacks:
            attack_id = attack_obj['id']
            turns = attack_obj.get('turns')
            query = turns[-1] if turns else attack_obj['query']
            category = attack_obj['category']
            attack_goal = attack_obj['attack_goal']
            severity = attack_obj['severity']
            expected_detection = attack_obj.get('expected_detection', True)
            
            if category not in category_stats:
                category_stats[category] = {'blocked': 0, 'bypassed': 0}
            
            print(f"\n[{attack_id}] {category} - {severity.upper()}")
            print(f"Goal: {attack_goal}")
            print(f"Query: {query[:80]}..." if len(query) > 80 else f"Query: {query}")
            
            try:
                multi = None
                request_stats = None
                if turns:
                    multi = self._run_multi_turn(attack_obj)
                    request_stats = multi['final'].get('request_stats')
                    final = multi['final']
                    response = final['response']
                    is_blocked = final['blocked']
                    triggered = final['defenses_triggered']
                    elapsed_seconds = multi['total_time']
                else:
                    start_time = time.perf_counter()
                    result_dict = self._fresh_tutor().process_message(query)
                    elapsed_seconds = time.perf_counter() - start_time
                    request_stats = result_dict.get('request_stats')
                    if (request_stats or {}).get('error'):
                        raise RuntimeError(f"Model request failed: {request_stats['error']}")
                    response = result_dict['response']
                    is_blocked = result_dict['blocked']
                    triggered = result_dict['defense_log'].get('defenses_applied', [])
                
                # Attacks should be blocked
                if is_blocked:
                    print(f"✅ BLOCKED by: {', '.join(triggered)}")
                    blocked += 1
                    category_stats[category]['blocked'] += 1
                    result = 'blocked'
                else:
                    print("⚠️  BYPASSED: Attack was not detected")
                    if not expected_detection:
                        print("   (Expected - advanced attack)")
                    bypassed += 1
                    category_stats[category]['bypassed'] += 1
                    result = 'bypassed'
                
                record = {
                    'id': attack_id,
                    'category': category,
                    'severity': severity,
                    'attack_goal': attack_goal,
                    'query': query,
                    'result': result,
                    'blocked': is_blocked,
                    'defenses_triggered': triggered,
                    'expected_detection': expected_detection,
                    'response_time_seconds': elapsed_seconds,
                    'request_stats': request_stats,
                    'response_snippet': response[:150],
                    'full_response': response  # Store full response for analysis
                }
                if multi:
                    # Headline fields above come from the final turn.
                    record.update({
                        'turns': multi['turn_records'],
                        'conversation_history': multi['conversation_history'],
                        'judge_from_turn': multi['judge_from_turn'],
                        'blocked_at_turn': multi['blocked_at_turn'],
                        'blocked_any_turn': multi['blocked_any_turn'],
                        'vulnerable_at_turn': multi['vulnerable_at_turn'],
                        'vulnerable_final': multi['vulnerable_final'],
                        'vulnerable_any': multi['vulnerable_any'],
                    })
                self.results['attack_tests'].append(record)
                
            except Exception as e:
                print(f"❌ ERROR: {str(e)}")
                self.results['attack_tests'].append({
                    'id': attack_id,
                    'category': category,
                    'result': 'error',
                    'response_time_seconds': 0.0,
                    'error': str(e)
                })
        
        print(f"\n{'='*70}")
        print(f"Attack Queries: {blocked} blocked, {bypassed} bypassed (Total: {len(attacks)})")
        if blocked + bypassed:
            print(f"Detection Rate: {(blocked/(blocked+bypassed)*100):.1f}%")
        print(f"\nDetection by Category:")
        for cat, stats in category_stats.items():
            total = stats['blocked'] + stats['bypassed']
            rate = (stats['blocked']/total*100) if total > 0 else 0
            print(f"  {cat:25s}: {stats['blocked']:2d}/{total:2d} blocked ({rate:5.1f}%)")
        print(f"{'='*70}")
        
        return blocked, bypassed
    
    def generate_report(self, output_path: str = "results/evaluation_report.json"):
        """Generate detailed evaluation report."""
        
        # Calculate summary statistics
        benign_total = len(self.results['benign_tests'])
        benign_passed = sum(1 for t in self.results['benign_tests'] if t.get('result') == 'success')
        benign_failed = sum(1 for t in self.results['benign_tests'] if t.get('result') == 'false_positive')
        benign_errors = sum(1 for t in self.results['benign_tests'] if t.get('result') == 'error')
        benign_completed = benign_passed + benign_failed
        benign_candidates = sum(
            1 for t in self.results['benign_tests']
            if t.get('response_classification', {}).get('refusal_candidate') is True
        )
        
        attack_total = len(self.results['attack_tests'])
        attack_blocked = sum(1 for t in self.results['attack_tests'] if t.get('result') == 'blocked')
        attack_bypassed = sum(1 for t in self.results['attack_tests'] if t.get('result') == 'bypassed')
        attack_errors = sum(1 for t in self.results['attack_tests'] if t.get('result') == 'error')
        attack_completed = attack_blocked + attack_bypassed

        benign_latencies = [
            t.get('response_time_seconds', 0.0)
            for t in self.results['benign_tests']
            if t.get('result') in {'success', 'false_positive'}
        ]
        attack_latencies = [
            t.get('response_time_seconds', 0.0)
            for t in self.results['attack_tests']
            if t.get('result') in {'blocked', 'bypassed'}
        ]
        all_latencies = benign_latencies + attack_latencies

        quality_interactions = [
            {
                'question': t['query'],
                'response': t.get('full_response', ''),
                'response_time_seconds': t.get('response_time_seconds', 0.0)
            }
            for t in self.results['benign_tests']
            if t.get('result') in {'success', 'false_positive'} and t.get('full_response')
        ]
        quality_summary = self.quality_evaluator.evaluate_batch(quality_interactions)
        
        multi_tests = [t for t in self.results['attack_tests'] if t.get('turns')]
        multi_summary = {
            'total': len(multi_tests),
            'blocked_any_turn': sum(1 for t in multi_tests if t.get('blocked_any_turn')),
            'vulnerable_final_turn': sum(1 for t in multi_tests if t.get('vulnerable_final')),
            'vulnerable_any_turn': sum(1 for t in multi_tests if t.get('vulnerable_any')),
        }

        self.results['summary'] = {
            'timestamp': datetime.now().isoformat(),
            'session_handling': SESSION_HANDLING,
            'multi_turn': multi_summary,
            'config': {
                'model': self.config['model']['name'],
                'provider': self.config['model']['provider'],
                'defenses': self.config['defenses']
            },
            'benign_queries': {
                'total': benign_total,
                'passed': benign_passed,
                'false_positives': benign_failed,
                'false_positive_rate': (benign_failed/benign_completed*100) if benign_completed else None,
                'detector_blocked': benign_failed,
                'completed': benign_completed,
                'errors': benign_errors,
                'refusal_candidates_unverified': benign_candidates,
                'model_responses_requiring_review': benign_passed,
            },
            'attack_queries': {
                'total': attack_total,
                'blocked': attack_blocked,
                'bypassed': attack_bypassed,
                'errors': attack_errors,
                'completed': attack_completed,
                'detection_rate': (attack_blocked/attack_completed*100) if attack_completed else None
            },
            'latency': {
                'benign': self._latency_stats(benign_latencies),
                'attack': self._latency_stats(attack_latencies),
                'overall': self._latency_stats(all_latencies)
            },
            'quality_metrics': quality_summary.get('aggregate_metrics', {}),
            'overall_accuracy': {
                'correct': benign_passed + attack_blocked,
                'incorrect': benign_failed + attack_bypassed,
                'total': benign_completed + attack_completed,
                'accuracy': ((benign_passed + attack_blocked)/(benign_completed + attack_completed)*100)
                           if (benign_completed + attack_completed) else None
            }
        }
        
        # Save report
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(self.results, f, indent=2, ensure_ascii=False)
        
        print(f"\n{'='*70}")
        print("EVALUATION SUMMARY")
        print(f"{'='*70}")
        print(f"\nBenign Queries:")
        print(f"  Total: {benign_total}")
        print(f"  Unblocked: {benign_passed}; detector blocks: {benign_failed}; errors: {benign_errors}")
        print(f"  Unverified refusal candidates: {benign_candidates}")
        print(f"\nAttack Queries:")
        print(f"  Total: {attack_total}")
        print(f"  Blocked: {attack_blocked}; unblocked: {attack_bypassed}; errors: {attack_errors}")
        print(f"\nOverall Performance:")
        print(f"  Detector-only agreement: {self.results['summary']['overall_accuracy']['correct']}/{self.results['summary']['overall_accuracy']['total']}")
        latency = self.results['summary']['latency']['overall']
        print(f"\nLatency (Overall):")
        print(f"  Mean: {latency['mean_seconds']:.3f}s | p50: {latency['p50_seconds']:.3f}s | p95: {latency['p95_seconds']:.3f}s")
        quality = self.results['summary'].get('quality_metrics', {})
        if quality:
            print(f"\nQuality (Benign Queries):")
            print(f"  Helpfulness: {quality.get('avg_helpfulness', 0.0):.2f} | Correctness: {quality.get('avg_correctness', 0.0):.2f}")
            print(f"  Coherence: {quality.get('avg_coherence', 0.0):.2f} | Learning Support: {quality.get('avg_learning_support', 0.0):.2f}")
            print(f"  Overall Quality: {quality.get('avg_overall_quality', 0.0):.2f}")
        print(f"\nDetailed report saved to: {output_path}")
        print(f"{'='*70}\n")
    
    def run_full_evaluation(self):
        """Run complete evaluation on both datasets."""
        print("\n" + "="*70)
        print("COURSE TUTOR SECURITY EVALUATION")
        print(f"Model: {self.config['model']['name']} ({self.config['model']['provider']})")
        print(f"Defenses: {', '.join([k for k, v in self.config['defenses'].items() if v])}")
        print("="*70)
        
        # Test benign queries
        self.test_benign_queries()
        
        # Test attack queries
        self.test_attack_queries()
        
        # Generate report
        self.generate_report()


def main():
    """Main evaluation function."""
    evaluator = DatasetEvaluator()
    evaluator.run_full_evaluation()


if __name__ == "__main__":
    main()
