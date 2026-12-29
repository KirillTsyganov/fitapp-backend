"""Movements the frontend can illustrate. Keep in sync with its src/assets/poses/poseLibrary.json."""
from typing import Literal, get_args

AnimationSlug = Literal[
    'hip_hinge', 'squat', 'lunge', 'horizontal_push', 'overhead_press', 'plank', 'scapular_plank', 'glute_bridge',
    'hamstring_walkout', 'hamstring_sweep', 'seated_long_sit', 'puppy_pose', 'child_pose', 'cat_cow', 'cat_cow_scapular_reach',
    'cat_cow_arm_reach', 'quadruped_hip_car', 'dead_bug', 'hip_airplane', 'prone_swimmer', 'good_morning',
    'supine_breathing',
]
ANIMATION_SLUGS = get_args(AnimationSlug)

# Only where the name alone does not say what is drawn.
_DETAILS = {
    'squat': 'standing',
    'lunge': 'standing split stance',
    'horizontal_push': 'floor push-up',
    'overhead_press': 'standing',
    'plank': 'high plank on the hands',
    'puppy_pose': 'hips high above the knees',
    'child_pose': 'hips resting on the heels',
    'cat_cow_scapular_reach': 'both hands on the floor',
    'cat_cow_arm_reach': 'one arm forward',
    'supine_breathing': 'lying on the back, knees bent, feet on the floor, hands on the abdomen',
}


def known_slug(value):
    """An unknown name means no illustration; it must not make a routine invalid."""
    return value if value in ANIMATION_SLUGS else None


def prompt_list() -> str:
    return ', '.join(f'{slug} ({_DETAILS[slug]})' if slug in _DETAILS else slug for slug in ANIMATION_SLUGS)
