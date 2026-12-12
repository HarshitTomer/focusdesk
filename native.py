#!/usr/bin/python3
"""Browser native messaging host. Receives foreground hostnames only."""
import os
import re
import select
import struct
import sys
import time
import json
from core import RUN, read, write, domain_match

def main():
    os.umask(0o077)
    RUN.mkdir(parents=True,exist_ok=True)
    entry=RUN/('browser-'+str(os.getpid()))
    try:
        while True:
            state=read(RUN/'web.json', {})
            if state.get('end',0)<=time.time():
                state['profile']='off'
            packet=json.dumps({k:state.get(k,[]) for k in ('profile','domains','allowed_sites','end')}).encode()
            sys.stdout.buffer.write(struct.pack('=I',len(packet))+packet)
            sys.stdout.buffer.flush()
            if not select.select([sys.stdin],[],[],2)[0]:
                continue
            head=os.read(0,4)
            if len(head)!=4:
                break
            size=struct.unpack('=I',head)[0]
            if size>2048:
                break
            data=b''
            while len(data)<size:
                chunk=os.read(0,size-len(data))
                if not chunk:
                    return
                data+=chunk
            msg=json.loads(data)
            host=msg.get('host','').lower()
            if not re.fullmatch(r'[a-z0-9.-]{0,253}',host) or domain_match(host,state.get('excluded_sites',[])) or state.get('paused'):
                host=''
            write(entry,{'host':host,'at':time.time(),'family':msg.get('family','')[:16]})
            # Send policy on a steady cadence even during tab changes.
            time.sleep(0.15)
    finally:
        entry.unlink(missing_ok=True)
if __name__=='__main__':
    main()
