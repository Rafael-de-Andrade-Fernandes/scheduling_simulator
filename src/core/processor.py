"""CPU simulada: o vínculo com o TCB é preservado para evitar migração desnecessária."""

# CPU simulada com vínculo bidirecional ao TCB que ocupa o processador.
class processor:
    def __init__(self, id):
        self.id = id
        self.task_running = None

    @property
    def current_job(self):
        occupant = self.task_running
        if occupant is not None and occupant.server_type is not None:
            return occupant.running_on[self]
        return occupant
