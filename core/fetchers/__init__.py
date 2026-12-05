"""
Util 工具包 - 多数据源股票数据获取模块

提供统一的股票日线数据获取接口，支持多个数据源自动切换。

数据源清单:
  - EastMoneyChannel : 东方财富 (push2his.eastmoney.com)
  - TencentChannel   : 腾讯财经 (web.ifzq.gtimg.cn)
  - NeteaseChannel   : 网易财经 (quotes.money.163.com)
  - SinaChannel      : 新浪财经 (money.finance.sina.com.cn)
  - BaostockChannel  : Baostock (www.baostock.com)
"""

from .multi_fetcher import StockDataFetcher
from .channel_base import BaseChannel
from .channel_eastmoney import EastMoneyChannel
from .channel_tencent import TencentChannel
from .channel_netease import NeteaseChannel
from .channel_sina import SinaChannel
from .channel_baostock import BaostockChannel
from .stock_converter import to_target_format

