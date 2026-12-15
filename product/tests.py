from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Avg, Case, Count, DecimalField, F, Max, Min, Sum, Value, When
from django.test import TestCase
from django.urls import reverse

from .models import Brand, Category, Product


def make_product(name='Shirt', price='10.00', is_sale=False, sale_price='0', category=None, brand=None):
    category = category or Category.objects.create(name='Clothes', image='uploads/category/c.jpg')
    brand = brand or Brand.objects.create(name='Acme', logo='uploads/brands/b.jpg')
    return Product.objects.create(
        name=name,
        slug=name.lower().replace(' ', '-'),
        price=Decimal(price),
        is_sale=is_sale,
        sale_price=Decimal(sale_price),
        category=category,
        brand=brand,
        image='uploads/product/p.jpg',
    )


def discount_expression():
    """Return a fresh conditional discount expression for Product queries."""
    return Case(
        When(is_sale=True, then=F('price') - F('sale_price')),
        default=Value(Decimal('0.00')),
        output_field=DecimalField(max_digits=6, decimal_places=2),
    )


class ProductModelTests(TestCase):
    def test_current_price_uses_sale_price_only_when_on_sale(self):
        self.assertEqual(make_product('A', price='10.00').current_price, Decimal('10.00'))
        on_sale = make_product('B', price='10.00', is_sale=True, sale_price='7.50')
        self.assertEqual(on_sale.current_price, Decimal('7.50'))

    def test_clean_rejects_invalid_sale_price(self):
        for sale_price in ('0', '10.00', '12.00'):
            product = make_product(f'P{sale_price}', price='10.00')
            product.is_sale = True
            product.sale_price = Decimal(sale_price)
            with self.assertRaises(ValidationError, msg=sale_price):
                product.clean()

    def test_clean_rejects_negative_price(self):
        product = make_product()
        product.price = Decimal('-1')
        with self.assertRaises(ValidationError):
            product.clean()

    def test_url_helpers_reverse(self):
        # Regression: get_add_to_cart_url used a non-existent "checkout:" namespace
        # and Category.get_absolute_url pointed at a product page.
        product = make_product()
        self.assertEqual(product.get_add_to_cart_url(), reverse('add_to_cart', args=[product.pk]))
        self.assertEqual(
            product.category.get_absolute_url(),
            f"{reverse('shop')}?category_id={product.category.pk}",
        )


class ProductORMTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(
            name='Clothes',
            image='uploads/category/c.jpg',
        )
        self.brand = Brand.objects.create(
            name='Acme',
            logo='uploads/brands/b.jpg',
        )
        self.sale = make_product(
            'Sale Shirt',
            price='20.00',
            is_sale=True,
            sale_price='15.00',
            category=self.category,
            brand=self.brand,
        )
        self.regular = make_product(
            'Regular Shirt',
            price='12.50',
            category=self.category,
            brand=self.brand,
        )
        self.deep_sale = make_product(
            'Deep Sale Shirt',
            price='50.00',
            is_sale=True,
            sale_price='42.50',
            category=self.category,
            brand=self.brand,
        )

    def create_second_category_with_products(self):
        shoes = Category.objects.create(
            name='Shoes',
            image='uploads/category/s.jpg',
        )
        make_product('Runner', price='30.00', category=shoes, brand=self.brand)
        make_product('Boot', price='40.00', category=shoes, brand=self.brand)
        return shoes

    def test_active_sale_discount_is_price_minus_sale_price(self):
        product = Product.objects.annotate(
            discount_amount=discount_expression()
        ).get(pk=self.sale.pk)
        self.assertEqual(product.discount_amount, Decimal('5.00'))

    def test_non_sale_product_has_zero_discount(self):
        product = Product.objects.annotate(
            discount_amount=discount_expression()
        ).get(pk=self.regular.pk)
        self.assertEqual(product.discount_amount, Decimal('0.00'))

    def test_each_product_receives_its_own_discount(self):
        discounts = {
            product.name: product.discount_amount
            for product in Product.objects.annotate(
                discount_amount=discount_expression()
            )
        }
        self.assertEqual(
            discounts,
            {
                'Sale Shirt': Decimal('5.00'),
                'Regular Shirt': Decimal('0.00'),
                'Deep Sale Shirt': Decimal('7.50'),
            },
        )

    def test_filter_by_annotated_discount(self):
        products = Product.objects.annotate(
            discount_amount=discount_expression()
        ).filter(discount_amount__gte=Decimal('5.00'))
        discounts = {product.name: product.discount_amount for product in products}

        self.assertEqual(
            discounts,
            {
                'Sale Shirt': Decimal('5.00'),
                'Deep Sale Shirt': Decimal('7.50'),
            },
        )
        self.assertNotIn('Regular Shirt', discounts)

    def test_order_by_annotated_discount_descending(self):
        products = Product.objects.annotate(
            discount_amount=discount_expression()
        ).order_by('-discount_amount')

        self.assertEqual(
            [product.name for product in products],
            ['Deep Sale Shirt', 'Sale Shirt', 'Regular Shirt'],
        )

    def test_aggregate_average_product_price(self):
        result = Product.objects.aggregate(avg_price=Avg('price'))
        self.assertEqual(result, {'avg_price': Decimal('27.50')})

    def test_aggregate_max_and_min_product_price(self):
        result = Product.objects.aggregate(
            max_price=Max('price'),
            min_price=Min('price'),
        )
        self.assertEqual(
            result,
            {
                'max_price': Decimal('50.00'),
                'min_price': Decimal('12.50'),
            },
        )

    def test_aggregate_sum_product_price(self):
        result = Product.objects.aggregate(total_price=Sum('price'))
        self.assertEqual(result, {'total_price': Decimal('82.50')})

    def test_aggregate_product_count(self):
        result = Product.objects.aggregate(product_count=Count('id'))
        self.assertEqual(result, {'product_count': 3})

    def test_annotate_average_price_per_category(self):
        self.create_second_category_with_products()

        averages = {
            category.name: category.avg_price
            for category in Category.objects.annotate(
                avg_price=Avg('product__price'),
                product_count=Count('product'),
            )
        }

        self.assertEqual(
            averages,
            {
                'Clothes': Decimal('27.50'),
                'Shoes': Decimal('35.00'),
            },
        )

    def test_annotate_product_count_per_category(self):
        self.create_second_category_with_products()

        counts = {
            category.name: category.product_count
            for category in Category.objects.annotate(
                avg_price=Avg('product__price'),
                product_count=Count('product'),
            )
        }

        self.assertEqual(counts, {'Clothes': 3, 'Shoes': 2})

    def test_empty_category_has_none_average_and_zero_count(self):
        empty = Category.objects.create(
            name='Empty',
            image='uploads/category/e.jpg',
        )

        category = Category.objects.annotate(
            avg_price=Avg('product__price'),
            product_count=Count('product'),
        ).get(pk=empty.pk)

        self.assertIsNone(category.avg_price)
        self.assertEqual(category.product_count, 0)

    def test_with_pricing_discount_amount_for_sale_product(self):
        product = Product.objects.with_pricing().get(pk=self.sale.pk)

        self.assertEqual(product.discount_amount, Decimal('5.00'))
        self.assertTrue(product.is_discounted)

    def test_with_pricing_discount_percentage_for_sale_product(self):
        product = Product.objects.with_pricing().get(pk=self.sale.pk)

        self.assertEqual(product.discount_percentage, Decimal('25.00'))

    def test_with_pricing_discount_percentage_for_deep_sale_product(self):
        product = Product.objects.with_pricing().get(pk=self.deep_sale.pk)

        self.assertEqual(product.discount_percentage, Decimal('15.00'))

    def test_with_pricing_non_sale_product_has_no_discount(self):
        product = Product.objects.with_pricing().get(pk=self.regular.pk)

        self.assertEqual(product.discount_amount, Decimal('0.00'))
        self.assertEqual(product.discount_percentage, Decimal('0.00'))
        self.assertFalse(product.is_discounted)

    def test_with_pricing_invalid_sale_price_has_no_discount(self):
        invalid = make_product(
            'Invalid Sale',
            price='10.00',
            is_sale=True,
            sale_price='0',
            category=self.category,
            brand=self.brand,
        )
        product = Product.objects.with_pricing().get(pk=invalid.pk)

        self.assertEqual(product.discount_amount, Decimal('0.00'))
        self.assertEqual(product.discount_percentage, Decimal('0.00'))
        self.assertFalse(product.is_discounted)

    def test_with_pricing_zero_price_does_not_divide_by_zero(self):
        free = make_product(
            'Free Item',
            price='0.00',
            is_sale=True,
            sale_price='0',
            category=self.category,
            brand=self.brand,
        )
        product = Product.objects.with_pricing().get(pk=free.pk)

        self.assertEqual(product.discount_amount, Decimal('0.00'))
        self.assertEqual(product.discount_percentage, Decimal('0.00'))
        self.assertFalse(product.is_discounted)

    def test_with_pricing_percentage_rounds_to_two_decimals(self):
        rounding = make_product(
            'Rounding Item',
            price='30.00',
            is_sale=True,
            sale_price='20.00',
            category=self.category,
            brand=self.brand,
        )
        product = Product.objects.with_pricing().get(pk=rounding.pk)

        self.assertEqual(product.discount_percentage, Decimal('33.33'))


class ProductDetailsViewTests(TestCase):
    def test_details_page_renders(self):
        product = make_product(is_sale=True, sale_price='5.00')
        response = self.client.get(reverse('product_details', args=[product.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, product.name)

    def test_unknown_product_is_404(self):
        response = self.client.get(reverse('product_details', args=[999]))
        self.assertEqual(response.status_code, 404)
