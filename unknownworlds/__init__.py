"""UnknownWorlds: embodied agents discovering hidden laws in procedurally generated alien worlds."""
from .agents import OllamaAgent, OracleAgent, RandomAgent, WaitAgent, make_agent
from .probes import make_probes, score
from .runner import run_episode, validate
from .sim import INTERACTIONS, Sim, normalize_action
from .world import BODY_VARS, World, generate_world

__version__ = "0.1.0"
