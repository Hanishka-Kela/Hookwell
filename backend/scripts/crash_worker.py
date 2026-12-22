import os

from app import worker


original_process_event = worker.process_event


def crash_during_processing(session, event):
    original_process_event(session, event)

    session.flush()

    print(f"Claimed event: {event.event_id}", flush=True)
    print("Ledger entries inserted", flush=True)
    print("Crashing before commit...", flush=True)

    os._exit(1)


worker.process_event = crash_during_processing

worker.process_next_event()