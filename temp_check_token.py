from bot.utils.crypto import decrypt_watch_token
from bot.services.nobar.room_manager import get_watch_room

def check():
    token = 'gAAAAABqGc7hXZ_w40gpPsQ5FfgqbJmiBx-4aC5HtagAUvgFF7jVmqHEJlPHy8QcL7PVI2UFrV4M49G1x2VvqZxcEVAgiLQJnxwy6vgqfvWN7ILbqIOufLqiVXU-U5p27okqhMrZEzw_C_W6bMabfrS9HbOtFtNd3vbSVaFAzCk4pG4nhUl1uD0vzdDARq1iIixV3Ht5ef6Q6UDOF5xSWxnVSrFhq8Spdfh1XWdslJxrBSIuf-tguTmqgurPs0hUvGmhQ_LdVF5-4QO13s8pSF6dKaOj_-eyKovzCyTlia8XIex4LuIZ9cQJ1aX2y_q2t3NuLNsPtUge5NWpXLeB07cN1SE53a_uhkOa65kfpyTLw_8qXFa3eIhcbdD0tpmVULUEKwxg9njxiBC7uV6c6N_BhV1Z5lv174IuipA0tNc6B7MqbDKcJbTNd-ANon2lLgTFOKqGvvIl8M-rfJ-bLsmbLMxI3ex0bTm1dl56t265m-ErjqhqNYdniX135EZo73STIuIgaVeq'
    
    payload = decrypt_watch_token(token)
    print('Payload:', payload)
    
    room = get_watch_room('NOBAR-VMUZS')
    if room:
        print('Room Host ID:', room.host_user_id)
        print('Room Movie ID:', room.movie_id)
    else:
        print('Room not found in DB')

if __name__ == '__main__':
    check()
