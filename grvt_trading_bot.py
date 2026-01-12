"""
Bot de Trading GRVT - Stratégie Double Ordre
Paire: BTC_USDT_Perp
Offset: 50 USD
Quantité: 0.05 BTC
Stop Loss: 20 USD
"""

import os
import sys
import time
import logging
import json
from datetime import datetime
from typing import Optional, Dict, Any
import requests

# Fix pour l'encodage Windows
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')

# Configuration
SYMBOL = "BTC_USDT_Perp"
OFFSET = 50.0  # USD
QUANTITY = 0.005  # BTC
STOP_LOSS = 2.0  # USD
STOP_LOSS_WAIT_SECONDS = 2 * 60 * 60  # 2 heures
CHECK_INTERVAL = 5  # secondes

# Limites de sécurité
MAX_DAILY_LOSS = 10.0  # USD
MAX_RETRIES = 3

# Configuration du logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('grvt_trading_bot.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class GRVTTradingBot:
    """Bot de trading automatisé pour GRVT Exchange"""

    def __init__(self):
        """Initialisation du bot avec les credentials depuis les variables d'environnement"""

        # Charger les credentials
        self.api_key = os.getenv('GRVT_API_KEY')
        self.api_secret = os.getenv('GRVT_API_SECRET')  # Pour certaines versions de l'API
        self.sub_account_id = os.getenv('GRVT_SUB_ACCOUNT_ID')
        self.environment = os.getenv('GRVT_ENV', 'testnet')  # Testnet par défaut pour démarrer

        if not all([self.api_key, self.sub_account_id]):
            raise ValueError(
                "Variables d'environnement manquantes. Définissez:\n"
                "GRVT_API_KEY, GRVT_SUB_ACCOUNT_ID"
            )

        # Configuration de l'API
        if self.environment == 'prod':
            self.auth_url = "https://edge.grvt.io/auth/api_key/login"
            self.market_data_url = "https://market-data.grvt.io"
            self.trading_url = "https://trades.grvt.io"
        else:
            self.auth_url = "https://edge.testnet.grvt.io/auth/api_key/login"
            self.market_data_url = "https://market-data.testnet.grvt.io"
            self.trading_url = "https://trades.testnet.grvt.io"

        self.session = requests.Session()
        self.cookie = None
        self.account_id = None

        # État du bot
        self.long_order_id: Optional[str] = None
        self.short_order_id: Optional[str] = None
        self.position_open = False
        self.position_side: Optional[str] = None
        self.daily_loss = 0.0
        self.last_reset_date = datetime.now().date()
        self.running = True

        logger.info("[OK] Bot GRVT initialisé avec succès")
        logger.info(f"Environment: {self.environment}")
        logger.info(f"Market Data URL: {self.market_data_url}")
        logger.info(f"Trading URL: {self.trading_url}")

    def _authenticate(self) -> bool:
        """S'authentifier et récupérer le cookie de session"""
        try:
            logger.info(f"Tentative d'authentification sur {self.auth_url}")

            # response = self.session.post(
            #     self.auth_url,
            #     json={"api_key": self.api_key},
            #     timeout=30,
            #     cookies={"rm": "true"},
            #     verify=False
            # )

            self.session = requests.Session()

            response = self.session.post(
                self.auth_url,
                json={"api_key": self.api_key},
                cookies={"rm": "true"},  # 👈 IMPORTANT
                headers={"Content-Type": "application/json"},
                verify=False
            )



            logger.info(f"Status code: {response.status_code}")
            logger.info(f"Réponse brute: {response.text[:500]}")  # Log des 500 premiers caractères

            response.raise_for_status()

            # Récupérer le cookie
            self.cookie = response.cookies.get_dict()
            logger.info(f"Cookies récupérés: {list(self.cookie.keys())}")

            # Récupérer l'account ID depuis la réponse
            data = response.json()
            logger.info(f"data récupérés dans l'auth: {data}")

            # Essayer différentes structures possibles
            self.account_id = (
                data.get('result', {}).get('account_id') or
                data.get('account_id') or
                data.get('data', {}).get('account_id') or
                self.sub_account_id  # Utiliser le sub_account_id fourni en fallback
            )

            if not self.account_id:
                logger.error(f"Account ID non trouvé. Structure de réponse: {json.dumps(data, indent=2)}")
                # Si on a le sub_account_id en env var, on continue quand même
                if self.sub_account_id:
                    logger.warning(f"Utilisation du SUB_ACCOUNT_ID fourni: {self.sub_account_id}")
                    self.account_id = self.sub_account_id
                else:
                    return False

            logger.info("[OK] Authentification réussie")
            logger.info(f"Account ID: {self.account_id}")
            return True

        except Exception as e:
            logger.error(f"[ERREUR] Échec d'authentification: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return False

    def _make_request(
        self,
        endpoint: str,
        data: Optional[Dict] = None,
        is_market_data: bool = False,
        use_lite: bool = True
    ) -> Dict[str, Any]:
        """Effectue une requête authentifiée à l'API GRVT"""

        # Choisir la bonne base URL
        base_url = self.market_data_url if is_market_data else self.trading_url

        # Choisir entre full et lite
        variant = "lite" if use_lite else "full"
        url = f"{base_url}/{variant}/v1/{endpoint}"

        headers = {
            'Content-Type': 'application/json',
            'X-Grvt-Account-Id': self.account_id
        }

        if self.cookie and 'gravity' in self.cookie:
            headers['Cookie'] = f"gravity={self.cookie['gravity']}"

        try:
            logger.info(f"[REQUEST] POST {url}")
            if not is_market_data:
                logger.info(f"[REQUEST] X-Grvt-Account-Id: {self.account_id}")
            if 'Cookie' in headers:
                logger.info(f"[REQUEST] Cookie: gravity={self.cookie['gravity'][:20]}...")
            logger.info(f"[REQUEST] Data: {json.dumps(data, indent=2) if data else '{}'}")

            logger.info("[DEBUG] Session cookies: %s", self.session.cookies.get_dict())
            
            response = self.session.post(
                url,
                json=data or {},
                headers=headers,
                timeout=30,
                verify=False
            )

            logger.info(f"[RESPONSE] Status: {response.status_code}")
            logger.info(f"[RESPONSE] Body: {response.text[:500]}")

            response.raise_for_status()

            return response.json()

        except requests.exceptions.RequestException as e:
            logger.error(f"[ERREUR] Requête API: {e}")
            raise

    def start(self):
        """Démarrage du bot"""
        logger.info("=" * 60)
        logger.info("DÉMARRAGE DU BOT DE TRADING GRVT")
        logger.info(f"Symbole: {SYMBOL}")
        logger.info(f"Quantité: {QUANTITY} BTC")
        logger.info(f"Offset: ${OFFSET}")
        logger.info(f"Stop Loss: ${STOP_LOSS}")
        logger.info(f"Perte max journalière: ${MAX_DAILY_LOSS}")
        logger.info("=" * 60)

        try:
            # S'authentifier
            if not self._authenticate():
                logger.error("[ERREUR] Impossible de s'authentifier")
                return

            # Vérifier la connexion
            if not self._test_connection():
                logger.error("[ERREUR] Impossible de se connecter à GRVT")
                return

            # Placer les ordres initiaux
            self._place_initial_orders()

            # Boucle principale
            while self.running:
                try:
                    self._reset_daily_loss_if_needed()

                    if self.position_open:
                        self._check_position()
                    else:
                        self._check_orders()

                    time.sleep(CHECK_INTERVAL)

                except KeyboardInterrupt:
                    logger.info("\n[ATTENTION] Arrêt demandé par l'utilisateur")
                    break
                except Exception as e:
                    logger.error(f"[ATTENTION] Erreur dans la boucle principale: {e}")
                    time.sleep(CHECK_INTERVAL)

        except Exception as e:
            logger.error(f"[ERREUR FATALE] {e}", exc_info=True)
        finally:
            self.stop()

    def _test_connection(self) -> bool:
        """Teste la connexion à l'API GRVT"""
        try:
            # Tester avec l'endpoint mini ticker
            result = self._make_request(
                'mini',
                {"i": SYMBOL},
                is_market_data=True,
                use_lite=True
            )
            logger.info("[OK] Connexion établie")
            ticker = result.get("r", {})
            price = ticker.get("lp", "N/A")

            logger.info("[OK] Connexion établie")
            logger.info(f"BTC Prix: {price}")
            return True
        except Exception as e:
            logger.error(f"[ERREUR] Échec de connexion: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return False

    def _get_current_price(self) -> float:
        """Récupère le prix actuel du BTC"""
        try:
            # Récupérer le mini ticker pour BTC_USDT_Perp
            result = self._make_request(
                'mini',
                {"i": SYMBOL},
                is_market_data=True,
                use_lite=True
            )

            ticker = result.get("r")
            if not ticker:
                raise Exception(f"Champ 'r' manquant dans la réponse: {result}")

            last_price = ticker.get("lp")
            if not last_price:
                raise Exception(f"Champ 'lp' manquant dans la réponse: {result}")

            return float(last_price)

        except Exception as e:
            logger.error(f"[ERREUR] Récupération prix: {e}")
            raise

    def _place_initial_orders(self):
        """Place les ordres initiaux (long et short)"""
        try:
            self._check_daily_loss_limit()

            current_price = self._get_current_price()
            logger.info(f"Prix actuel BTC: ${current_price:.2f}")

            # Calculer les prix
            short_price = current_price + OFFSET
            long_price = current_price - OFFSET

            # Placer ordre SHORT (vente) au-dessus du prix actuel
            self.short_order_id = self._place_limit_order(
                side='SELL',
                price=short_price,
                quantity=QUANTITY
            )
            logger.info(f"[OK] Ordre SHORT placé à ${short_price:.2f} - ID: {self.short_order_id}")

            # Placer ordre LONG (achat) en-dessous du prix actuel
            self.long_order_id = self._place_limit_order(
                side='BUY',
                price=long_price,
                quantity=QUANTITY
            )
            logger.info(f"[OK] Ordre LONG placé à ${long_price:.2f} - ID: {self.long_order_id}")

        except Exception as e:
            logger.error(f"[ERREUR] Placement ordres initiaux: {e}")
            raise

    def _place_limit_order(
        self,
        side: str,
        price: float,
        quantity: float
    ) -> str:
        """Place un ordre limit avec retry"""
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                order_data = {
                    "sub_account_id": self.sub_account_id,
                    "instrument": SYMBOL,
                    "order_type": "LIMIT",
                    "side": side,
                    "limit_price": str(price),
                    "size": str(quantity),
                    "time_in_force": "GTC",
                    "post_only": False
                }

                result = self._make_request(
                    'create_order',
                    order_data,
                    is_market_data=False,
                    use_lite=False
                )

                order_id = result.get('order', {}).get('order_id')

                if not order_id:
                    raise Exception(f"Order ID non retourné. Réponse: {result}")

                return order_id

            except Exception as e:
                if attempt < MAX_RETRIES:
                    logger.warning(f"[ATTENTION] Tentative {attempt} échouée: {e}")
                    logger.warning(f"[ATTENTION] Retry dans 5s...")
                    time.sleep(5)
                else:
                    logger.error(f"[ERREUR] Échec après {MAX_RETRIES} tentatives")
                    raise

    def _check_orders(self):
        """Vérifie si un ordre a été rempli"""
        try:
            # Récupérer tous les ordres ouverts
            result = self._make_request(
                'open_orders',
                {"sub_account_id": self.sub_account_id},
                is_market_data=False
            )

            open_orders = result.get('orders', [])
            open_order_ids = [o.get('order_id') for o in open_orders]

            # Vérifier si l'ordre LONG a été rempli
            if self.long_order_id and self.long_order_id not in open_order_ids:
                logger.info("[OK] Ordre LONG rempli!")
                self._handle_order_filled('BUY')
                return

            # Vérifier si l'ordre SHORT a été rempli
            if self.short_order_id and self.short_order_id not in open_order_ids:
                logger.info("[OK] Ordre SHORT rempli!")
                self._handle_order_filled('SELL')
                return

        except Exception as e:
            logger.error(f"[ERREUR] Vérification ordres: {e}")

    def _handle_order_filled(self, side: str):
        """Gère un ordre qui a été rempli"""
        self.position_open = True
        self.position_side = side

        # Annuler l'ordre opposé
        if side == 'BUY' and self.short_order_id:
            self._cancel_order(self.short_order_id)
            self.short_order_id = None
        elif side == 'SELL' and self.long_order_id:
            self._cancel_order(self.long_order_id)
            self.long_order_id = None

        logger.info(f"Position {side} ouverte")

    def _check_position(self):
        """Vérifie l'état de la position ouverte"""
        try:
            result = self._make_request(
                'positions',
                {"sub_account_id": self.sub_account_id},
                is_market_data=False
            )

            positions = result.get('positions', [])

            # Filtrer pour notre symbole
            open_positions = [
                p for p in positions
                if p.get('instrument') == SYMBOL
                and float(p.get('size', 0)) != 0
            ]

            if not open_positions:
                logger.info("[OK] Position clôturée!")
                self._handle_position_closed()

        except Exception as e:
            logger.error(f"[ERREUR] Vérification position: {e}")

    def _handle_position_closed(self):
        """Gère la clôture d'une position"""
        try:
            # Pour simplifier, on considère que c'est un stop loss si la position a duré moins de 1 minute
            # (dans un vrai bot, il faudrait tracker le prix d'entrée et comparer)
            closed_by_stop_loss = False  # À améliorer

            self.position_open = False
            self.position_side = None
            self.long_order_id = None
            self.short_order_id = None

            if closed_by_stop_loss:
                # Calculer et enregistrer la perte
                loss = QUANTITY * STOP_LOSS
                self.daily_loss += loss

                logger.warning(f"[ATTENTION] Position clôturée par STOP LOSS")
                logger.warning(f"[ATTENTION] Perte: ${loss:.2f}")
                logger.warning(f"[ATTENTION] Perte journalière totale: ${self.daily_loss:.2f}")

                # Vérifier la limite de perte
                self._check_daily_loss_limit()

                # Attendre 2h avant de replacer les ordres
                logger.info(f"[ATTENTE] 2h avant replacement des ordres...")
                time.sleep(STOP_LOSS_WAIT_SECONDS)

            else:
                logger.info("[OK] Position clôturée en profit - Replacement immédiat")

            # Replacer les ordres
            self._place_initial_orders()

        except Exception as e:
            logger.error(f"[ERREUR] Gestion clôture position: {e}")

    def _cancel_order(self, order_id: str):
        """Annule un ordre"""
        try:
            self._make_request(
                'cancel_order',
                {
                    "sub_account_id": self.sub_account_id,
                    "order_id": order_id
                },
                is_market_data=False,
                use_lite=False
            )
            logger.info(f"[OK] Ordre {order_id} annulé")
        except Exception as e:
            logger.warning(f"[ATTENTION] Impossible d'annuler l'ordre {order_id}: {e}")

    def _check_daily_loss_limit(self):
        """Vérifie et applique la limite de perte journalière"""
        if self.daily_loss >= MAX_DAILY_LOSS:
            logger.critical(f"[STOP] LIMITE DE PERTE JOURNALIÈRE ATTEINTE: ${self.daily_loss:.2f}")
            logger.critical(f"[STOP] Le bot s'arrête pour votre sécurité")
            self.running = False
            raise Exception("Limite de perte journalière atteinte")

    def _reset_daily_loss_if_needed(self):
        """Réinitialise le compteur de pertes si nouveau jour"""
        current_date = datetime.now().date()
        if current_date != self.last_reset_date:
            logger.info(f"[INFO] Nouveau jour - Réinitialisation du compteur de pertes")
            logger.info(f"[INFO] Pertes d'hier: ${self.daily_loss:.2f}")
            self.daily_loss = 0.0
            self.last_reset_date = current_date

    def stop(self):
        """Arrête le bot proprement"""
        logger.info("Arrêt du bot...")

        try:
            # Annuler tous les ordres ouverts
            if self.long_order_id:
                self._cancel_order(self.long_order_id)
            if self.short_order_id:
                self._cancel_order(self.short_order_id)
        except Exception as e:
            logger.error(f"[ERREUR] Lors de l'annulation des ordres: {e}")

        self.running = False
        logger.info("[OK] Bot arrêté proprement")


def main():
    """Point d'entrée principal"""

    # Vérifier les variables d'environnement
    required_vars = ['GRVT_API_KEY', 'GRVT_SUB_ACCOUNT_ID']
    missing_vars = [var for var in required_vars if not os.getenv(var)]

    if missing_vars:
        print("[ERREUR] Variables d'environnement manquantes:")
        for var in missing_vars:
            print(f"   - {var}")
        print("\nDéfinissez-les avec:")
        print("export GRVT_API_KEY='votre_api_key'")
        print("export GRVT_SUB_ACCOUNT_ID='votre_sub_account_id'")
        print("export GRVT_ENV='testnet'  # ou 'prod' pour production")
        return

    try:
        bot = GRVTTradingBot()
        bot.start()
    except KeyboardInterrupt:
        logger.info("\n[ATTENTION] Arrêt par l'utilisateur")
    except Exception as e:
        logger.error(f"[ERREUR FATALE] {e}", exc_info=True)


if __name__ == "__main__":
    main()