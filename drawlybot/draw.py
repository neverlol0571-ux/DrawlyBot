import secrets

def choose_winners(participants, winner_count):
    """Choose distinct participants uniformly using Python's OS-backed CSPRNG."""
    if winner_count < 1:
        raise ValueError("winner_count должен быть положительным")
    if winner_count > len(participants):
        raise ValueError("Победителей не может быть больше участников")
    pool = list(participants)
    winners = []
    for _ in range(winner_count):
        index = secrets.randbelow(len(pool))
        winners.append(pool.pop(index))
    return winners
