-- Seed data and a small function: nested dollar-quoted text must not count as branches.
CREATE OR REPLACE FUNCTION public.full_name(p_first text, p_last text)
RETURNS text LANGUAGE sql AS $$
  SELECT CASE WHEN p_last IS NULL THEN p_first ELSE p_first || ' ' || p_last END;
$$;

DO $seed$
DECLARE
  source jsonb := $doc$["If it looks too good, when in doubt, check it and report it or ask an adult."]$doc$;
BEGIN
  INSERT INTO public.tips(body) SELECT value FROM jsonb_array_elements_text(source)
  ON CONFLICT DO NOTHING;
END;
$seed$;
