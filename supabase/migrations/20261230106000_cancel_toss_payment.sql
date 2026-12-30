CREATE OR REPLACE FUNCTION public.cancel_payment(
    p_order_id uuid,
    p_profile_id uuid,
    p_payment_key text
)
RETURNS text
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    v_order_profile_id uuid;
    v_order_status text;
    v_payment_key text;
    v_item record;
BEGIN
    IF p_order_id IS NULL
       OR p_profile_id IS NULL
       OR p_payment_key IS NULL
       OR p_payment_key !~ '^[A-Za-z0-9_-]{1,200}$' THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'invalid_cancellation_request';
    END IF;

    SELECT o.profile_id, o.status, o.payment_key
    INTO v_order_profile_id, v_order_status, v_payment_key
    FROM public.orders AS o
    WHERE o.id = p_order_id
    FOR UPDATE;

    IF NOT FOUND OR v_order_profile_id IS DISTINCT FROM p_profile_id THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0002',
            MESSAGE = 'order_not_owned';
    END IF;

    IF v_order_status = 'cancelled'
       AND v_payment_key IS NOT DISTINCT FROM p_payment_key THEN
        RETURN 'already_applied';
    END IF;

    IF v_order_status <> 'paid'
       OR v_payment_key IS DISTINCT FROM p_payment_key THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_not_paid_or_payment_key_mismatch';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.order_items AS oi
        WHERE oi.order_id = p_order_id
    ) OR EXISTS (
        SELECT 1
        FROM public.order_items AS oi
        WHERE oi.order_id = p_order_id
          AND (
              oi.option_id IS NULL
              OR oi.quantity IS NULL
              OR oi.quantity < 1
          )
    ) THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_items_invalid';
    END IF;

    FOR v_item IN
        SELECT oi.option_id, sum(oi.quantity)::bigint AS quantity
        FROM public.order_items AS oi
        WHERE oi.order_id = p_order_id
        GROUP BY oi.option_id
        ORDER BY oi.option_id
    LOOP
        UPDATE public.product_options AS po
        SET stock = po.stock + v_item.quantity
        WHERE po.id = v_item.option_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION USING
                ERRCODE = 'P0001',
                MESSAGE = 'product_option_not_found';
        END IF;
    END LOOP;

    UPDATE public.orders AS o
    SET status = 'cancelled',
        updated_at = pg_catalog.now(),
        payment_recovery_required = false,
        payment_recovery_reason = NULL
    WHERE o.id = p_order_id
      AND o.profile_id = p_profile_id
      AND o.status = 'paid'
      AND o.payment_key = p_payment_key;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_cancellation_failed';
    END IF;

    RETURN 'applied';
END;
$function$;

REVOKE ALL ON FUNCTION public.cancel_payment(uuid, uuid, text)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cancel_payment(uuid, uuid, text)
    TO service_role;
