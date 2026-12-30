ALTER TABLE public.orders
    ADD COLUMN IF NOT EXISTS payment_recovery_required boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS payment_recovery_reason text;

CREATE OR REPLACE FUNCTION public.complete_payment(
    p_order_id uuid,
    p_profile_id uuid,
    p_payment_key text,
    p_amount numeric
)
RETURNS text
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    v_order_profile_id uuid;
    v_order_status text;
    v_order_amount numeric;
    v_shipping_fee numeric;
    v_payment_key text;
    v_item_total numeric;
    v_item record;
BEGIN
    IF p_order_id IS NULL
       OR p_profile_id IS NULL
       OR p_payment_key IS NULL
       OR p_payment_key !~ '^[A-Za-z0-9_-]{1,200}$'
       OR p_amount IS NULL
       OR p_amount <= 0
       OR p_amount <> trunc(p_amount) THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'invalid_payment_request';
    END IF;

    SELECT o.profile_id, o.status, o.total_amount, o.shipping_fee, o.payment_key
    INTO v_order_profile_id, v_order_status, v_order_amount, v_shipping_fee,
         v_payment_key
    FROM public.orders AS o
    WHERE o.id = p_order_id
    FOR UPDATE;

    IF NOT FOUND OR v_order_profile_id IS DISTINCT FROM p_profile_id THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0002',
            MESSAGE = 'order_not_owned';
    END IF;

    IF v_order_amount IS DISTINCT FROM p_amount
       OR v_order_amount <> trunc(v_order_amount) THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'payment_amount_mismatch';
    END IF;

    IF v_order_status = 'paid' THEN
        IF v_payment_key IS DISTINCT FROM p_payment_key THEN
            RAISE EXCEPTION USING
                ERRCODE = 'P0001',
                MESSAGE = 'payment_key_mismatch';
        END IF;

        UPDATE public.orders AS o
        SET payment_recovery_required = false,
            payment_recovery_reason = NULL
        WHERE o.id = p_order_id
          AND o.profile_id = p_profile_id;

        RETURN 'already_applied';
    END IF;

    IF v_order_status <> 'pending' OR v_payment_key IS NOT NULL THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_not_pending';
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

    SELECT sum(oi.price * oi.quantity)
    INTO v_item_total
    FROM public.order_items AS oi
    WHERE oi.order_id = p_order_id;

    IF v_item_total + v_shipping_fee IS DISTINCT FROM v_order_amount THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_items_amount_mismatch';
    END IF;

    FOR v_item IN
        SELECT oi.option_id, sum(oi.quantity)::bigint AS quantity
        FROM public.order_items AS oi
        WHERE oi.order_id = p_order_id
        GROUP BY oi.option_id
        ORDER BY oi.option_id
    LOOP
        UPDATE public.product_options AS po
        SET stock = po.stock - v_item.quantity
        WHERE po.id = v_item.option_id
          AND po.stock >= v_item.quantity;

        IF NOT FOUND THEN
            RAISE EXCEPTION USING
                ERRCODE = 'P0001',
                MESSAGE = 'insufficient_stock';
        END IF;
    END LOOP;

    DELETE FROM public.carts AS c
    USING (
        SELECT oi.option_id, sum(oi.quantity) AS quantity
        FROM public.order_items AS oi
        WHERE oi.order_id = p_order_id
        GROUP BY oi.option_id
    ) AS oi
    WHERE c.profile_id = p_profile_id
      AND c.option_id = oi.option_id
      AND c.quantity = oi.quantity;

    UPDATE public.orders AS o
    SET status = 'paid',
        payment_key = p_payment_key,
        paid_at = pg_catalog.now(),
        updated_at = pg_catalog.now(),
        payment_recovery_required = false,
        payment_recovery_reason = NULL
    WHERE o.id = p_order_id
      AND o.profile_id = p_profile_id
      AND o.status = 'pending'
      AND o.total_amount = p_amount;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_completion_failed';
    END IF;

    RETURN 'applied';
END;
$function$;

REVOKE ALL ON FUNCTION public.complete_payment(uuid, uuid, text, numeric)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.complete_payment(uuid, uuid, text, numeric)
    TO service_role;
