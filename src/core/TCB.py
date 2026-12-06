"""Bloco de controle por instância, separado de processadores e renderização."""
import math

from task_fields import normalize_task_id, parse_events, period_kind, server_type_of, absolute_deadline_of, SPORADIC

# Estados possíveis de uma instância (como um enum em C).
# O nome em português é o mesmo que aparece na interface.
NEW = "Nova"                # ainda não chegou
READY = "Pronta"            # chegou e espera por uma CPU
RUNNING = "Executando"      # está em uma CPU
SUSPENDED = "Suspensa"      # chegou, mas foi suspensa manualmente
FINISHED = "Finalizada"     # terminou de executar
REMOVED = "Removida"        # foi removida pelo usuário
QUEUED = "Na fila"          # aperiódica/esporádica que chegou e espera um servidor (fila de aperiódicas)
BOUND = "Em atendimento"    # aperiódica/esporádica que um servidor tirou da fila e espera CPU (só ele a executa)
IDLE = "Ociosa"             # servidor sem capacidade ou sem pedido para atender (não disputa CPU)


# Estado de uma instância periódica, incluindo características e consumo de CPU.
class TCB:
    def __init__(self, task_line):
        # 1. Pré-processamento: remove espaços em branco das extremidades
        fields = [field.strip() for field in task_line]

        # 2. Atribuição dos campos base (equivalente aos membros de uma struct em C)
        self.display_id = fields[0]
        self.id = normalize_task_id(self.display_id)
        self.color = fields[1]
        self.arrival = int(fields[2])
        self.duration = int(fields[3])
        self.period = int(fields[4])
        self.deadline = int(fields[5])

        # 3. Estado dinâmico de execução
        self.computational_time = 0
        self.instance_number = 1
        self.processor = None
        self.is_late = False
        # Estado atual da instância (um dos valores acima) e a ordem em que entrou nele.
        # A ordem faz o papel da posição na fila: quem entrou antes fica na frente.
        self.state = NEW
        self.state_order = 0
        # A suspensão manual vale para a família e acompanha novas cópias.
        # Se for verdadeira, a instância chega ao ingresso já suspensa, sem entrar na fila de prontos.
        self.starts_suspended = False

        # 4. Campos de servidor (ver servers.py). Só têm uso quando server_type não é None.
        #    capacity: capacidade que resta (a máxima é "duration"); serving: aperiódicas atendidas;
        #    running_on: CPUs ocupadas e a instância que o servidor executa em cada uma;
        #    period_start/next_replenish: início do período atual e do próximo;
        #    replenishments: reposições agendadas [instante, quantidade] (servidor esporádico);
        #    active_start/consumed: intervalo ativo atual e o consumo nele (servidor esporádico).
        self.server_type = server_type_of(self.id)
        self.capacity = self.duration
        self.serving = []
        self.running_on = {}
        self.period_start = self.arrival
        self.next_replenish = self.arrival
        self.replenishments = []
        self.active_start = None
        self.consumed = 0

        # 5. Prazos absolutos calculados
        self.end_period = self.arrival + self.period
        self.absolute_deadline = absolute_deadline_of(self.arrival, self.deadline)

        # 6. Lista de eventos opcionais
        # Na tarefa esporádica são os instantes das ocorrências (ver parse_events em task_fields.py)
        if len(fields) > 6 and fields[6]:
            self.events = parse_events(fields[6], self.period)
        else:
            self.events = []

    # Prazo relativo para comparar tarefas (aperiódica sem prazo, valor 0, conta como infinito).
    @property
    def relative_deadline(self):
        if self.deadline == 0:
            return math.inf
        return self.deadline

    # Período que dá a prioridade no RM: o próprio período (periódica), o intervalo mínimo
    # (esporádica, |período|) ou, na aperiódica, que não tem taxa, o prazo relativo (sem
    # prazo: prioridade mais baixa). Só importa para aperiódicas/esporádicas quando
    # concorrem direto (sem servidor).
    @property
    def rate_period(self):
        if self.period > 0:
            return self.period
        if self.period < 0:
            return -self.period
        return self.relative_deadline

    # Tipo da tarefa: PERIODIC, APERIODIC ou SPORADIC (ver task_fields.py).
    @property
    def kind(self):
        return period_kind(self.period)

    # Deriva o próximo ingresso pelo período e calcula seu próprio prazo absoluto.
    # (Só tarefas periódicas criam a próxima instância aos poucos.)
    def create_next_instance(self):
        return self.new_instance(self.instance_number + 1, self.end_period)

    # Cria uma instância nova (vazia) da mesma tarefa, com o número e o ingresso dados.
    def new_instance(self, number, arrival):
        # Cria uma nova instância vazia sem reprocessar strings
        next_instance = TCB.__new__(TCB)

        # Copia características estáticas do descritor de tarefa
        next_instance.id = self.id
        next_instance.display_id = self.display_id
        next_instance.color = self.color
        next_instance.duration = self.duration
        next_instance.period = self.period
        next_instance.deadline = self.deadline
        next_instance.events = list(self.events)  # Cópia rasa da lista de eventos
        next_instance.starts_suspended = self.starts_suspended
        # Servidores nunca são copiados assim (são uma instância só); os campos ficam vazios.
        next_instance.server_type = self.server_type
        next_instance.capacity = self.duration
        next_instance.serving = []
        next_instance.running_on = {}
        next_instance.period_start = arrival
        next_instance.next_replenish = arrival
        next_instance.replenishments = []
        next_instance.active_start = None
        next_instance.consumed = 0

        # Inicializa estado dinâmico da nova instância
        next_instance.instance_number = number
        next_instance.computational_time = 0
        next_instance.processor = None
        next_instance.is_late = False
        next_instance.state = NEW
        next_instance.state_order = 0

        # Atualiza a linha temporal para o próximo ciclo periódico
        next_instance.arrival = arrival
        next_instance.end_period = next_instance.arrival + next_instance.period
        next_instance.absolute_deadline = absolute_deadline_of(next_instance.arrival, next_instance.deadline)

        return next_instance

    # Descreve características e estado dinâmico para os logs da simulação.
    def __str__(self):
        return (
            f"Task ID {self.id}:\n"
            f"  - Color: {self.color}\n"
            f"  - Arrival: {self.arrival}\n"
            f"  - Duration: {self.duration}\n"
            f"  - Period: {self.period}\n"
            f"  - Deadline: {self.deadline}\n"
            f"  - Events: {self.events}\n"
            f"  - Computational Time: {self.computational_time}\n"
            f"  - Instance Number: {self.instance_number}\n"
            f"  - End Period: {self.end_period}\n"
            f"  - Absolute Deadline: {self.absolute_deadline}\n"
            f"  - Is Late: {self.is_late}"
        )


# Devolve as instâncias que existem desde o início de uma definição de tarefa:
#   periódica e aperiódica: só ela mesma (as próximas periódicas nascem aos poucos)
#   esporádica: uma instância para cada instante da lista de eventos. O ingresso da definição
#   é o instante de criação e cada instante é relativo a ele (item 1.3 do projeto B).
def make_instances(task):
    if task.kind != SPORADIC:
        return [task]
    creation = task.arrival
    times = [int(text) for text in task.events]
    task.arrival = creation + times[0]
    task.end_period = task.arrival
    task.absolute_deadline = absolute_deadline_of(task.arrival, task.deadline)
    instances = [task]
    for number in range(2, len(times) + 1):
        instances.append(task.new_instance(number, creation + times[number - 1]))
    return instances
