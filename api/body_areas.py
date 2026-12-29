"""The fixed list of body areas that links exercises, logged workouts and the coach's view of the user."""
import re
from typing import Literal, get_args

BodyArea = Literal[
    'chest', 'upper_back', 'shoulders', 'arms', 'core', 'lower_back', 'hips', 'glutes', 'quads', 'hamstrings', 'calves',
]
BODY_AREAS = get_args(BodyArea)

# Only for routines saved before exercises carried areas. First match wins, so specific movements come first.
_INFERENCE = [
    (r'cat.?(and.?)?cow|cat.?camel|spinal|thoracic', ['upper_back', 'lower_back'], ['core']),
    (r'plank|dead.?bug|hollow|core|crunch|sit.?up|anti.?(rotation|extension)', ['core'], ['shoulders']),
    (r'hip.?(car|circle|airplane|rotation|flexor|mobility)|90.?90|pigeon|frog|adductor', ['hips'], ['glutes']),
    (r'leg.?curl|walk.?out|hamstring|leg.?raise|long.?sit|forward.?fold|knee.?flexion', ['hamstrings'], ['hips']),
    (r'bridge|thrust', ['glutes'], ['hamstrings', 'core']),
    (r'hinge|deadlift|\brdl\b|good.?morning|swing', ['hamstrings', 'glutes'], ['lower_back']),
    (r'calf|calves|ankle|heel.?raise', ['calves'], []),
    (r'squat|lunge|step.?up|knee.?dominant|knee.?extension|wall.?sit', ['quads', 'glutes'], ['hamstrings', 'core']),
    (r'overhead|vertical.?push|pike|handstand|shoulder|scapula', ['shoulders'], ['arms', 'upper_back']),
    (r'push.?up|bench|chest|horizontal.?push|\bdips?\b', ['chest'], ['shoulders', 'arms']),
    (r'\brows?\b|pull|chin.?up|swimmer|lats?\b|face.?pull', ['upper_back'], ['arms', 'shoulders']),
    (r'puppy|child', ['shoulders', 'upper_back'], ['hips']),
    (r'curl|tricep|bicep|wrist|forearm', ['arms'], []),
    (r'superman|back.?extension|cobra', ['lower_back'], ['glutes']),
]


def infer_areas(name: str, target_pattern: str = '') -> tuple[list[str], list[str]]:
    """Best guess of (primary, secondary) areas; the name is more specific than the pattern. Unknown gives ([], [])."""
    for text in (name, target_pattern):
        text = str(text or '').replace('_', ' ')
        for pattern, primary, secondary in _INFERENCE:
            if re.search(pattern, text, re.I):
                return list(primary), list(secondary)
    return [], []
