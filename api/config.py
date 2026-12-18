"""Exercise configuration and defaults."""
from typing import List, TypedDict


class ExerciseConfig(TypedDict):
    """Exercise definition."""
    exercise: str
    reps: int


# Default circuit exercises - easily customizable per user/session
DEFAULT_CIRCUIT_EXERCISES: List[ExerciseConfig] = [
    {'exercise': 'pushups', 'reps': 20},
    {'exercise': 'lunges', 'reps': 20},
]

# Reps per round = sum of all exercise reps in circuit
DEFAULT_REPS_PER_ROUND = sum(e['reps'] for e in DEFAULT_CIRCUIT_EXERCISES)

# User settings defaults
DEFAULT_MIN_ROUNDS = 2
DEFAULT_MAX_ROUNDS = 8
DEFAULT_REPS_PER_EXERCISE = 20
