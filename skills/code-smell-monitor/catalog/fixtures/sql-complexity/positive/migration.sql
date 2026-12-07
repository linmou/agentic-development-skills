-- A grading function with many branches.
CREATE OR REPLACE FUNCTION public.grade(p_score int, p_mode text, p_flags jsonb)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_label text := 'none';  -- 'IF' and 'WHEN' inside strings are not code
BEGIN
  IF p_score IS NULL OR p_mode IS NULL THEN RAISE EXCEPTION 'MISSING'; END IF;
  IF p_mode = 'exam' AND p_flags ? 'late' THEN v_label := 'late';
  ELSIF p_mode = 'exam' AND p_flags ? 'retake' THEN v_label := 'retake';
  ELSIF p_mode = 'practice' OR p_mode = 'warmup' THEN v_label := 'practice';
  END IF;
  FOR i IN 1..3 LOOP
    IF p_score > 90 THEN v_label := v_label || 'A';
    ELSIF p_score > 80 THEN v_label := v_label || 'B';
    ELSIF p_score > 70 THEN v_label := v_label || 'C';
    END IF;
  END LOOP;
  RETURN CASE WHEN p_score > 95 THEN 'top' WHEN p_score > 50 THEN 'pass' WHEN p_score > 30 THEN 'retry' ELSE v_label END;
EXCEPTION
  WHEN division_by_zero THEN RETURN 'error';
  WHEN others THEN RETURN 'unknown';
END;
$$;
