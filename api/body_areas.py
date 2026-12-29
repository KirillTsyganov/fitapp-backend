"""The fixed list of body areas that links exercises, logged workouts and the coach's view of the user."""
from typing import Literal, get_args

BodyArea = Literal[
    'chest', 'upper_back', 'shoulders', 'arms', 'core', 'lower_back', 'hips', 'glutes', 'quads', 'hamstrings', 'calves',
]
BODY_AREAS = get_args(BodyArea)
