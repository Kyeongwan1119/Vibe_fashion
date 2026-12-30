CREATE OR REPLACE FUNCTION public.set_pending_order_amount(p_order_id uuid)
RETURNS TABLE (shipping_fee numeric, total_amount numeric)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    v_profile_id uuid := auth.uid();
    v_order public.orders%ROWTYPE;
    v_item_count bigint;
    v_invalid_item_count bigint;
    v_subtotal numeric;
    v_shipping_fee numeric;
    v_total_amount numeric;
BEGIN
    IF v_profile_id IS NULL OR p_order_id IS NULL THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'invalid_order_request';
    END IF;

    SELECT o.*
    INTO v_order
    FROM public.orders AS o
    WHERE o.id = p_order_id
    FOR UPDATE;

    IF NOT FOUND OR v_order.profile_id IS DISTINCT FROM v_profile_id THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_not_owned';
    END IF;

    IF v_order.status <> 'pending' THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_not_pending';
    END IF;

    SELECT
        count(*),
        COALESCE(sum(oi.price * oi.quantity), 0),
        count(*) FILTER (
            WHERE oi.product_id IS NULL
               OR oi.option_id IS NULL
               OR oi.quantity < 1
               OR p.id IS NULL
               OR p.is_active IS DISTINCT FROM TRUE
               OR p.name IS DISTINCT FROM oi.product_name
               OR po.id IS NULL
               OR po.product_id IS DISTINCT FROM oi.product_id
               OR po.color IS DISTINCT FROM oi.color
               OR po.size IS DISTINCT FROM oi.size
               OR oi.price IS DISTINCT FROM
                    (COALESCE(p.sale_price, p.price)
                     + COALESCE(po.additional_price, 0))
        )
    INTO v_item_count, v_subtotal, v_invalid_item_count
    FROM public.order_items AS oi
    LEFT JOIN public.products AS p ON p.id = oi.product_id
    LEFT JOIN public.product_options AS po ON po.id = oi.option_id
    WHERE oi.order_id = p_order_id;

    IF v_item_count = 0 OR v_invalid_item_count > 0 THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_items_invalid';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM public.order_items AS oi
        JOIN public.product_options AS po ON po.id = oi.option_id
        WHERE oi.order_id = p_order_id
        GROUP BY po.id, po.stock
        HAVING sum(oi.quantity) > po.stock
    ) THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'insufficient_stock';
    END IF;

    v_shipping_fee := CASE WHEN v_subtotal >= 50000 THEN 0 ELSE 3000 END;
    v_total_amount := v_subtotal + v_shipping_fee;

    IF v_total_amount <> trunc(v_total_amount) THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'invalid_order_amount';
    END IF;

    IF v_order.total_amount = 0 AND v_order.shipping_fee = 0 THEN
        UPDATE public.orders AS o
        SET total_amount = v_total_amount,
            shipping_fee = v_shipping_fee,
            updated_at = pg_catalog.now()
        WHERE o.id = p_order_id
          AND o.profile_id = v_profile_id
          AND o.status = 'pending'
          AND o.total_amount = 0
          AND o.shipping_fee = 0;

        IF NOT FOUND THEN
            RAISE EXCEPTION USING
                ERRCODE = 'P0001',
                MESSAGE = 'order_amount_update_failed';
        END IF;
    ELSIF v_order.total_amount IS DISTINCT FROM v_total_amount
       OR v_order.shipping_fee IS DISTINCT FROM v_shipping_fee THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_amount_mismatch';
    END IF;

    RETURN QUERY SELECT v_shipping_fee, v_total_amount;
END;
$function$;

REVOKE ALL ON FUNCTION public.set_pending_order_amount(uuid)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.set_pending_order_amount(uuid)
    TO authenticated;

GRANT INSERT (
    profile_id,
    order_number,
    shipping_address,
    recipient_name,
    recipient_phone,
    status,
    shipping_fee,
    total_amount
) ON public.orders TO authenticated;
