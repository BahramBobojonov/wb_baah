import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from sqlalchemy.orm import Session
from sqlalchemy import text
from db import get_db_session, WBAnalytics
from config import logger
from datetime import datetime, timedelta

st.set_page_config(page_title="WB Analytics Dashboard", layout="wide")

def load_data():
    """Load wb_analytics data."""
    with get_db_session() as db:
        # Query all or recent data
        analytics = db.query(WBAnalytics).order_by(WBAnalytics.date_from.desc()).all()
        return analytics

@st.cache_data
def get_data():
    return load_data()

def main():
    st.title("🏪 Wildberries Analytics Dashboard")
    st.markdown("Визуализация ключевых метрик: продажи, возвраты, комиссия, прибыль и т.д.")

    data = get_data()
    if not data:
        st.warning("Нет данных в wb_analytics. Запустите сбор данных через CLI.")
        return

    df = pd.DataFrame([{
        'date_from': a.date_from,
        'date_to': a.date_to,
        'prodazha_do_komissii': a.prodazha_do_komissii,
        'vozvrat_do_komissii': a.vozvrat_do_komissii,
        'komossia': a.komossia,
        'margin_after_commission': a.margin_after_commission,
        # Add other fields as needed
    } for a in data])

    # Date range filter
    col1, col2 = st.columns(2)
    with col1:
        start_date = st.date_input("Дата начала", value=df['date_from'].min())
    with col2:
        end_date = st.date_input("Дата конца", value=df['date_from'].max())

    filtered_df = df[(df['date_from'] >= start_date) & (df['date_from'] <= end_date)]

    if filtered_df.empty:
        st.warning("Нет данных для выбранного периода.")
        return

    # Key Metrics
    st.header("Ключевые метрики")
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.metric("Продажи до комиссии", f"{filtered_df['prodazha_do_komissii'].sum():,.0f} ₽")
    with col2:
        st.metric("Возвраты до комиссии", f"{filtered_df['vozvrat_do_komissii'].sum():,.0f} ₽")
    with col3:
        st.metric("Комиссия", f"{filtered_df['komossia'].sum():,.0f} ₽")
    with col4:
        st.metric("Маржа после комиссии", f"{filtered_df['margin_after_commission'].mean():.2%}")

    # Sales vs Returns Chart
    st.header("Продажи vs Возвраты")
    fig1 = px.bar(filtered_df, x='date_from', y=['prodazha_do_komissii', 'vozvrat_do_komissii'],
                  title="Продажи и возвраты по периодам",
                  barmode='group')
    st.plotly_chart(fig1, use_container_width=True)

    # Commission and Margin Line Chart
    st.header("Комиссия и маржа")
    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(x=filtered_df['date_from'], y=filtered_df['komossia'], mode='lines', name='Комиссия'))
    fig2.add_trace(go.Scatter(x=filtered_df['date_from'], y=filtered_df['margin_after_commission']*100, mode='lines', name='Маржа (%)', yaxis='y2'))
    fig2.update_layout(title="Динамика комиссии и маржи", yaxis2=dict(title="Маржа (%)", side="right", overlaying="y"))
    st.plotly_chart(fig2, use_container_width=True)

    # Profit (simplified as prodazha - komossia - etc., but use available)
    st.header("Прибыль")
    df['profit'] = df['prodazha_posle_komissii'] - df['vozvrat_posle_komissii'] - df['komossia']
    filtered_df['profit'] = filtered_df['prodazha_posle_komissii'] - filtered_df['vozvrat_posle_komissii'] - filtered_df['komossia']
    fig3 = px.line(filtered_df, x='date_from', y='profit', title="Итоговая прибыль по периодам")
    st.plotly_chart(fig3, use_container_width=True)

    # Additional sections for logistics, fines, taxes (expand with more fields)
    st.header("Другие метрики")
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Штрафы и компенсации")
        fines = filtered_df[['oplata_braka', 'kompensaciya_braka', 'oplata_poteryannogo_tovara']].sum().sum()
        st.metric("Общие штрафы", f"{fines:,.0f} ₽")
    with col2:
        st.subheader("Логистика и хранение")
        # Placeholder; add fields if available
        st.info("Расширьте модель для логистики.")

if __name__ == "__main__":
    main()