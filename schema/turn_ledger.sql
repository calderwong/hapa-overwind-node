-- Separate ledger-origin subscriber history; never reconciled against Second Brain.
CREATE TABLE IF NOT EXISTS hapa_turn_ledger_batches (
 origin TEXT NOT NULL, sequence BIGINT NOT NULL, sha256 TEXT NOT NULL,
 receipt_id TEXT NOT NULL UNIQUE, recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 packet JSONB NOT NULL, PRIMARY KEY(origin,sequence)
);
CREATE TABLE IF NOT EXISTS hapa_turn_ledger_records (
 reference TEXT PRIMARY KEY, record JSONB NOT NULL,
 receipt_id TEXT NOT NULL REFERENCES hapa_turn_ledger_batches(receipt_id)
);
CREATE INDEX IF NOT EXISTS hapa_turn_ledger_search ON hapa_turn_ledger_records
 USING GIN (to_tsvector('simple',(record->>'name')||' '||(record->>'summary')));
CREATE OR REPLACE FUNCTION hapa_turn_ledger_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'turn ledger subscriber history is append only'; END $$;
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgname='hapa_turn_ledger_batches_immutable') THEN
  CREATE TRIGGER hapa_turn_ledger_batches_immutable BEFORE UPDATE OR DELETE ON hapa_turn_ledger_batches FOR EACH ROW EXECUTE FUNCTION hapa_turn_ledger_immutable();
 END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgname='hapa_turn_ledger_records_immutable') THEN
  CREATE TRIGGER hapa_turn_ledger_records_immutable BEFORE UPDATE OR DELETE ON hapa_turn_ledger_records FOR EACH ROW EXECUTE FUNCTION hapa_turn_ledger_immutable();
 END IF;
END $$;
CREATE OR REPLACE FUNCTION hapa_append_turn_ledger_batch(p JSONB, h TEXT) RETURNS JSONB LANGUAGE plpgsql AS $$
DECLARE old hapa_turn_ledger_batches%ROWTYPE; seq BIGINT; rid TEXT; r JSONB; existing JSONB;
BEGIN
 PERFORM pg_advisory_xact_lock(817432,1);
 seq:=(p->>'sequence')::bigint; rid:='turn-ledger-receipt:'||h;
 IF p->>'origin'<>'hapa-turns-ledger' OR p->>'schema'<>'hapa.turn-ledger.batch.v1' OR seq<1 THEN RAISE EXCEPTION 'invalid origin envelope'; END IF;
 SELECT * INTO old FROM hapa_turn_ledger_batches WHERE origin=p->>'origin' AND sequence=seq;
 IF FOUND THEN
  IF old.sha256<>h OR old.packet<>p THEN RAISE EXCEPTION 'origin sequence conflict'; END IF;
  RETURN jsonb_build_object('ok',true,'outcome','idempotent_duplicate','durable',true,'backend','postgres','receipt_id',old.receipt_id,'sequence',seq,'sha256',h);
 END IF;
 IF seq<>(SELECT COALESCE(MAX(sequence),0)+1 FROM hapa_turn_ledger_batches WHERE origin=p->>'origin') THEN RAISE EXCEPTION 'origin sequence gap'; END IF;
 INSERT INTO hapa_turn_ledger_batches(origin,sequence,sha256,receipt_id,packet) VALUES(p->>'origin',seq,h,rid,p);
 FOR r IN SELECT value FROM jsonb_array_elements(p->'records') LOOP
  SELECT record INTO existing FROM hapa_turn_ledger_records WHERE reference=r->>'reference';
  IF FOUND THEN
   IF existing<>r THEN RAISE EXCEPTION 'immutable reference conflict'; END IF;
  ELSE INSERT INTO hapa_turn_ledger_records(reference,record,receipt_id) VALUES(r->>'reference',r,rid);
  END IF;
 END LOOP;
 RETURN jsonb_build_object('ok',true,'outcome','appended','durable',true,'backend','postgres','receipt_id',rid,'sequence',seq,'sha256',h,'records',jsonb_array_length(p->'records'),'search','postgres','redis','not_projected','elasticsearch','not_projected');
END $$;
