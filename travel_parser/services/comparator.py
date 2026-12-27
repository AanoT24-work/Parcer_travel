"""Сервис сравнительного анализа цен и агрегации сопоставлений отелей."""
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from travel_parser.domain.enums import ComparisonWinner, OperatorRole
from travel_parser.domain.models import ComparisonSummary, PriceComparisonRow, TourOffer
from travel_parser.services.normalizer import (
    is_hotel_match,
    normalize_hotel_name,
    normalize_room_type,
    room_similarity,
)
from travel_parser.utils.logger import logger


class TourPriceComparator:
    """Сервис, сопоставляющий предложения нанимателя и конкурентов для расчета разницы цен и формирования аналитических выводов."""

    def __init__(
        self,
        similarity_threshold: float = 0.82,
        room_similarity_threshold: float = 0.70,
    ) -> None:
        self.similarity_threshold = similarity_threshold
        # Порог сопоставления категорий номеров МЕЖДУ операторами.
        # Работает только вместе с проверкой совстречаемости ниже.
        self.room_similarity_threshold = room_similarity_threshold

    def compare(self, offers: List[TourOffer]) -> Tuple[List[PriceComparisonRow], ComparisonSummary]:
        """Комплексное сопоставление цен между туроператорами по всем собранным предложениям туров."""
        logger.info(f"Starting price comparison across {len(offers)} offers")

        employer_offers = [o for o in offers if o.operator_role == OperatorRole.EMPLOYER]
        competitor_offers = [o for o in offers if o.operator_role == OperatorRole.COMPETITOR]

        logger.info(
            f"Dataset breakdown: {len(employer_offers)} employer offers, "
            f"{len(competitor_offers)} competitor offers"
        )

        # 1. Кластеризация предложений по отелю, дате, ночам и питанию
        clusters = self._cluster_offers(employer_offers, competitor_offers)

        # 2. Построение строк детального сопоставления
        comparison_rows: List[PriceComparisonRow] = []
        for cluster_key, cluster_items in clusters.items():
            row = self._create_comparison_row(cluster_items)
            if row:
                comparison_rows.append(row)

        # 3. Сортировка: сначала предложения, где наниматель выгоднее, затем по размеру скидки
        comparison_rows.sort(
            key=lambda r: (
                0 if r.winner == ComparisonWinner.EMPLOYER_CHEAPER else 1,
                r.difference_rub if r.difference_rub is not None else 999999999,
            )
        )

        # 4. Расчет сводных метрик KPI
        summary = self._generate_summary(offers, employer_offers, competitor_offers, comparison_rows)
        logger.info(
            f"Comparison completed: {len(comparison_rows)} product clusters. "
            f"Employer wins: {summary.employer_cheaper_count} ({summary.employer_advantage_percent:.1f}%)"
        )

        return comparison_rows, summary

    @staticmethod
    def _build_cooccurrence_index(
        offers: List[TourOffer],
    ) -> Dict[str, Dict[str, set]]:
        """Какие категории номеров каждый оператор показывает в одной выдаче по отелю.

        Если оператор перечисляет "Deluxe Room" и "Super Deluxe Room" рядом
        по разным ценам — это доказанно разные номера, и склеивать их нельзя
        ни при каком пороге схожести.
        """
        index: Dict[str, Dict[str, set]] = defaultdict(lambda: defaultdict(set))
        for offer in offers:
            index[offer.hotel_normalized][offer.operator_name].add(
                normalize_room_type(offer.room_type)
            )
        return index

    def _rooms_can_merge(
        self,
        hotel_normalized: str,
        room_a: str,
        room_b: str,
        cooccurrence: Dict[str, Dict[str, set]],
    ) -> bool:
        """Можно ли считать две категории номеров одним и тем же продуктом."""
        if room_a == room_b:
            return True

        view_markers = {"sunrise", "sunset"}
        view_a = set(room_a.split()) & view_markers
        view_b = set(room_b.split()) & view_markers
        if view_a != view_b:
            return False

        for rooms in cooccurrence.get(hotel_normalized, {}).values():
            if room_a in rooms and room_b in rooms:
                return False

        return room_similarity(room_a, room_b) >= self.room_similarity_threshold

    def _cluster_offers(
        self,
        employer_offers: List[TourOffer],
        competitor_offers: List[TourOffer],
    ) -> Dict[str, Dict[str, List[TourOffer]]]:
        """Группировка предложений по отелю, дате, ночам, питанию и категории номера."""
        clusters: Dict[str, Dict[str, List[TourOffer]]] = defaultdict(
            lambda: {"employer": [], "competitors": []}
        )

        cooccurrence = self._build_cooccurrence_index(employer_offers + competitor_offers)

        fast_lookup: Dict[tuple, List[str]] = defaultdict(list)
        hotel_token_lookup: Dict[tuple, List[str]] = defaultdict(list)
        exact_hotel_lookup: Dict[tuple, List[str]] = defaultdict(list)

        def find_matching_cluster(
            hotel_raw: str,
            hotel_norm: str,
            checkin: str,
            nights: int,
            meal: str,
            room_norm: str,
        ) -> Optional[str]:
            block = (checkin, nights, meal)
            normalized = hotel_norm or normalize_hotel_name(hotel_raw)
            candidates: List[str] = list(exact_hotel_lookup[(block, normalized)])
            if not candidates:
                candidate_set = set()
                for token in normalized.split():
                    candidate_set.update(hotel_token_lookup[(block, token)])
                candidates = sorted(candidate_set)
            # Preserve typo-only fuzzy matching as a rare fallback, while the
            # normal path is O(candidates) rather than O(all report rows).
            if not candidates:
                candidates = fast_lookup[block]

            best_match = None
            best_similarity = -1.0
            for matched_key in candidates:
                parts = matched_key.split("|||")
                c_hotel, c_room = parts[0], parts[4]
                if not is_hotel_match(c_hotel, hotel_raw, self.similarity_threshold):
                    continue
                if self._rooms_can_merge(hotel_norm, c_room, room_norm, cooccurrence):
                    if c_room == room_norm:
                        return matched_key
                    similarity = room_similarity(c_room, room_norm)
                    if similarity > best_similarity:
                        best_similarity = similarity
                        best_match = matched_key
            return best_match

        def assign(offer: TourOffer, bucket: str) -> None:
            checkin_str = offer.checkin_date.isoformat()
            room_norm = normalize_room_type(offer.room_type)
            matched_key = find_matching_cluster(
                offer.hotel_name, offer.hotel_normalized,
                checkin_str, offer.nights, offer.meal_type, room_norm,
            )
            if not matched_key:
                matched_key = (
                    f"{offer.hotel_name}|||{checkin_str}|||{offer.nights}"
                    f"|||{offer.meal_type}|||{room_norm}"
                )
                block = (checkin_str, offer.nights, offer.meal_type)
                fast_lookup[block].append(matched_key)
                normalized = offer.hotel_normalized or normalize_hotel_name(offer.hotel_name)
                exact_hotel_lookup[(block, normalized)].append(matched_key)
                for token in normalized.split():
                    hotel_token_lookup[(block, token)].append(matched_key)
            clusters[matched_key][bucket].append(offer)

        # Сначала наниматель — он задаёт опорные кластеры.
        for offer in employer_offers:
            assign(offer, "employer")
        for offer in competitor_offers:
            assign(offer, "competitors")

        return clusters

    def _create_comparison_row(
        self, cluster_data: Dict[str, List[TourOffer]]
    ) -> Optional[PriceComparisonRow]:
        """Формирование объекта PriceComparisonRow со сравнением минимальной цены нанимателя и минимальной цены конкурентов."""
        emp_list = cluster_data["employer"]
        comp_list = cluster_data["competitors"]

        if not emp_list and not comp_list:
            return None

        # Опорное предложение для извлечения метаданных
        ref_offer = emp_list[0] if emp_list else comp_list[0]

        # 1. Все предложения нанимателя
        emp_best: Optional[TourOffer] = None
        emp_price: Optional[float] = None
        emp_max_price: Optional[float] = None
        if emp_list:
            emp_best = min(emp_list, key=lambda o: o.price_rub)
            emp_price = emp_best.price_rub
            emp_max_price = max(emp_list, key=lambda o: o.price_rub).price_rub

        # 2. Предложения конкурентов
        competitors_all_offers: Dict[str, List[TourOffer]] = defaultdict(list)
        comp_best: Optional[TourOffer] = None
        comp_best_price: Optional[float] = None
        comp_best_operator: Optional[str] = None

        comp_max_price: Optional[float] = None

        for c_offer in comp_list:
            competitors_all_offers[c_offer.operator_name].append(c_offer)

        if comp_list:
            comp_best = min(comp_list, key=lambda o: o.price_rub)
            comp_best_price = comp_best.price_rub
            comp_best_operator = comp_best.operator_name
            comp_max_price = max(comp_list, key=lambda o: o.price_rub).price_rub

        # 3. Расчет разницы и определение победителя
        diff_rub: Optional[float] = None
        diff_rub_max: Optional[float] = None
        diff_original: Optional[float] = None
        diff_pct: Optional[float] = None
        diff_pct_max: Optional[float] = None
        winner: ComparisonWinner = ComparisonWinner.EQUAL
        recommendation: str = ""

        if emp_price is not None and comp_best_price is not None:
            # Вычисляем минимальную разницу (между лучшей ценой конкурента и лучшей нанимателя)
            diff_rub = emp_price - comp_best_price
            diff_pct = (diff_rub / comp_best_price) * 100 if comp_best_price > 0 else 0.0
            
            # Вычисляем максимальную разницу (худшая цена конкурента - худшая цена нанимателя)
            diff_rub_max = emp_max_price - comp_max_price if emp_max_price and comp_max_price else None
            if diff_rub_max is not None and comp_max_price > 0:
                diff_pct_max = (diff_rub_max / comp_max_price) * 100

            if emp_best and comp_best and emp_best.currency == comp_best.currency:
                diff_original = emp_best.price - comp_best.price

            operator_best_prices = {
                operator: min(items, key=lambda offer: offer.price_rub).price_rub
                for operator, items in competitors_all_offers.items()
                if items
            }
            operator_differences_pct = {
                operator: ((price - emp_price) / emp_price) * 100
                for operator, price in operator_best_prices.items()
                if emp_price > 0
            }
            min_operator_diff = min(
                operator_differences_pct.values(),
                default=0.0,
            )

            # Match the signed Min Diff % displayed in Excel, using the
            # employer price as denominator. Exactly +/-50% stays in comparison.
            if abs(min_operator_diff) > 50.0:
                winner = ComparisonWinner.ANOMALY
                recommendation = (
                    f"Аномальная минимальная разница ({min_operator_diff:.1f}%). "
                    "Требуется ручная проверка сопоставления и тарифа."
                )
            elif diff_rub < -50:  # Порог в 50 рублей для исключения незначительных погрешностей
                winner = ComparisonWinner.EMPLOYER_CHEAPER
                recommendation = (
                    f"Наниматель выгоднее на {abs(diff_rub):,.0f} ₽ ({abs(diff_pct):.1f}%). "
                    f"Конкурентное преимущество перед {comp_best_operator}."
                )
            elif diff_rub > 50:
                winner = ComparisonWinner.COMPETITOR_CHEAPER
                recommendation = (
                    f"Конкурент ({comp_best_operator}) дешевле на {diff_rub:,.0f} ₽ (+{diff_pct:.1f}%). "
                    f"Рекомендуется скорректировать цену."
                )
            else:
                winner = ComparisonWinner.EQUAL
                recommendation = "Цены практически одинаковы."
        elif emp_price is not None and comp_best_price is None:
            winner = ComparisonWinner.NO_COMPETITOR
            recommendation = "Эксклюзивное предложение нанимателя (у конкурентов не найдено)."
        elif emp_price is None and comp_best_price is not None:
            winner = ComparisonWinner.NO_EMPLOYER
            recommendation = f"Предложение доступно только у {comp_best_operator}."

        return PriceComparisonRow(
            hotel_name=ref_offer.hotel_name,
            hotel_stars=ref_offer.hotel_stars,
            hotel_resort=ref_offer.hotel_resort,
            checkin_date=ref_offer.checkin_date,
            nights=ref_offer.nights,
            meal_type=ref_offer.meal_type,
            room_type_employer=emp_best.room_type if emp_best else None,
            room_type_competitor=comp_best.room_type if comp_best else None,
            employer_offer=emp_best,
            employer_all_offers=emp_list,
            employer_price=emp_price,
            employer_max_price=emp_max_price,
            competitor_best_price=comp_best_price,
            competitor_max_price=comp_max_price if comp_list else None,
            competitor_best_operator=comp_best_operator,
            competitors_all_offers=dict(competitors_all_offers),
            difference_rub=diff_rub,
            difference_rub_max=diff_rub_max,
            difference_original=diff_original,
            difference_percent=diff_pct,
            difference_percent_max=diff_pct_max,
            winner=winner,
            recommendation=recommendation,
        )

    def _generate_summary(
        self,
        all_offers: List[TourOffer],
        employer_offers: List[TourOffer],
        competitor_offers: List[TourOffer],
        comparison_rows: List[PriceComparisonRow],
    ) -> ComparisonSummary:
        """Расчет высокоуровневых KPI-метрик для сводного дашборда."""
        op_counts: Dict[str, int] = defaultdict(int)
        for o in all_offers:
            op_counts[o.operator_name] += 1

        matched_rows = [r for r in comparison_rows if r.employer_price is not None and r.competitor_best_price is not None and r.winner != ComparisonWinner.ANOMALY]
        emp_cheaper = [r for r in matched_rows if r.winner == ComparisonWinner.EMPLOYER_CHEAPER]
        comp_cheaper = [r for r in matched_rows if r.winner == ComparisonWinner.COMPETITOR_CHEAPER]
        equal_cnt = [r for r in matched_rows if r.winner == ComparisonWinner.EQUAL]

        total_matched = len(matched_rows)
        emp_win_pct = (len(emp_cheaper) / total_matched * 100.0) if total_matched > 0 else 0.0

        avg_discount = 0.0
        if emp_cheaper:
            avg_discount = sum(abs(r.difference_rub or 0.0) for r in emp_cheaper) / len(emp_cheaper)

        emp_unique_hotels = len(set(o.hotel_normalized for o in employer_offers))
        employer_unique_variants = len(
            {
                (
                    o.hotel_normalized,
                    o.checkin_date,
                    o.nights,
                    o.meal_type,
                    normalize_room_type(o.room_type),
                )
                for o in employer_offers
            }
        )
        matched_unique_hotels = len(set(r.hotel_name for r in matched_rows))

        return ComparisonSummary(
            total_offers_parsed=len(all_offers),
            total_employer_offers=len(employer_offers),
            total_competitor_offers=len(competitor_offers),
            total_matched_comparisons=total_matched,
            employer_unique_variants=employer_unique_variants,
            employer_unique_hotels=emp_unique_hotels,
            matched_unique_hotels=matched_unique_hotels,
            employer_cheaper_count=len(emp_cheaper),
            competitor_cheaper_count=len(comp_cheaper),
            equal_price_count=len(equal_cnt),
            employer_advantage_percent=round(emp_win_pct, 1),
            average_discount_rub=round(avg_discount, 2),
            operators_offer_counts=dict(op_counts),
            generated_at=datetime.now(),
        )
