"""Command-center exception types."""

class CommandCenterError(RuntimeError):
    pass


class MissionNotFound(CommandCenterError):
    pass


class InvalidMissionTransition(CommandCenterError):
    pass
